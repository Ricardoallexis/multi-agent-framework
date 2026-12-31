// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Extension «apps» (#apps, INS-T05): shows connection status, INS-T03 permission template status, and only the missing step.
import "./i18n.js";
import { html, useEffect, useRef, useState } from "../../vendor/htm-preact-standalone.module.js";
import { ApiError, apiGet, apiPost, apiPut } from "../../js/api.js";
import { registerHelp, registerView } from "../../js/extensions.js";
import { appName } from "../../js/app-names.js";   // UX-T37
import { currentMode, modeKey } from "../../js/gui-mode.js";   // SIM-T03
import { Help, helpFor } from "../../js/help.js";
import { errorParts, errorText, fmtDate } from "../../js/text.js";
import { currentLanguage, t } from "../../js/i18n.js";
import { StatusChip } from "../../js/ui/status-chip.js";
import { Tabs } from "../../js/ui/tabs.js";
import { Wait } from "../../js/ui/wait.js";   // UX-T23
import { HELP } from "./help.js";
import { buildAppsView, canShowAllReady, checkAnswered, checkStarted, checksWait, consoleOutcome, defaultModelEffort, doItForMeSummary, draftModelKey, draftModelView, draftReasonText, effortCheckModels, effortCheckQuota, executableErrorText, executableOutcome, groupModelsByType, guideMeView, helpUrlFor, markRows, newChecks, rowsToCheck, runRowChecks, safeHttpsUrl, showSignInAfterConsole } from "./model.js";
import { activationNote, stopAllConfirmText, rememberExecutorName } from "./activation-model.js";   // EJE-T02
import { activateExecutor, deactivateExecutor, requestActivation, stopAllExecutors } from "./activation.js";
import { AcpPanel, AcpProbeButton } from "./acp.js";   // ACP-T04
import { DiscoveryCard } from "./discovery.js";   // EXA-T05
import { AgentsSection } from "./add-agent.js";   // EXA-T06
import { RecipeSection } from "./recipe.js";
import { DISCOVERY_PATH, isUnanswered } from "./discovery-model.js";
import { AgentBox } from "./agent-box.js";   // AGE-T01
import { afterReading, agentModels, boxItem, withBoxPause } from "./agent-box-model.js";
import { RENEW_AGAIN_MS, RENEW_TRIES } from "../../js/renewing-read.js";   // MOD-T12

registerHelp(HELP, "apps");

const chipLabels = (chip = null) => ({
  ok: { text: t("ext.apps.status.ready"), tone: "success", shape: "disc", explanation: t("ext.apps.chip.ready") },
  waiting: { text: t("ext.apps.status.missing_step"), tone: "warning", shape: "diamond", explanation: t("ext.apps.chip.missing_step") },
  unknown: { text: t("ext.apps.status.unknown"), tone: "neutral", shape: "ring", explanation: t("ext.apps.chip.unknown") },
  error: { text: t("ext.apps.reason.unavailable"), tone: "danger", shape: "square", explanation: t("ext.apps.chip.unavailable") },
  conflict: { text: t("ext.apps.status.conflict"), tone: "danger", shape: "square",
    explanation: t("ext.apps.chip.conflict") },
  unverified: { text: t("ext.apps.status.unverified"), tone: "neutral", shape: "ring", explanation: t("ext.apps.chip.unverified") },
  unsearched: { text: t("ext.apps.discovery.chip"), tone: "neutral", shape: "ring", explanation: t("ext.apps.chip.unsearched") },   // EXA-T05
  // GUI5-T35: a row nobody measured yet says «Checking…»; a row measured before the page opened says «Updating…».
  checking: { text: t("ext.apps.checking"), tone: "neutral", shape: "ring", pulse: true, explanation: t("ext.apps.chip.checking") },
  // GUI5-T54b: a saved result says how old it is while it is measured again; an app that did not answer in time says so.
  updating: { text: chip && chip.status === "updating" ? chip.label : t("ext.apps.updating"), tone: "neutral", shape: "ring", pulse: true, explanation: t("ext.apps.chip.updating") },
  timed_out: { text: t("ext.apps.status.timed_out"), tone: "warning", shape: "diamond", explanation: t("ext.apps.chip.timed_out") },
  connected: { text: t("ext.apps.status.connected"), tone: "success", shape: "disc", explanation: t("ext.apps.chip.connected") },
  key_invalid: { text: t("ext.apps.status.key_invalid"), tone: "danger", shape: "square", explanation: t("ext.apps.chip.key_invalid") },
  no_access: { text: t("ext.apps.status.no_access"), tone: "danger", shape: "square", explanation: t("ext.apps.chip.no_access") },
  limit_reached: { text: t("ext.apps.status.limit_reached"), tone: "danger", shape: "square", explanation: t("ext.apps.chip.limit_reached") },
  // EJE-T02: the five states of an executor («Activar»).
  not_installed: { text: t("ext.apps.activation.state.not_installed"), tone: "danger", shape: "square", explanation: t("ext.apps.chip.not_installed") },
  no_session: { text: t("ext.apps.activation.state.no_session"), tone: "warning", shape: "diamond", explanation: t("ext.apps.chip.no_session") },
  ready: { text: t("ext.apps.activation.state.ready"), tone: "warning", shape: "diamond", explanation: t("ext.apps.chip.activation_ready") },
  active: { text: t("ext.apps.activation.state.active"), tone: "success", shape: "disc", explanation: t("ext.apps.chip.active") },
  paused: { text: t("ext.apps.activation.state.paused"), tone: "warning", shape: "diamond", explanation: t("ext.apps.chip.paused") },
});

const CONSOLE_POLL_MS = 4000;
const CONSOLE_POLL_MISSES = 5;   // UX-T46: this many polls in a row with no answer (20 s) and the page stops watching the window

// UX-T23: one main action per card (`item.primary`, model.js); a card that does not say it keeps its buttons as they are.
const actionClass = (item, action) => (!item.primary || item.primary === action ? "btn" : "btn secondary");

// AGE-T01: the confirmation of a step has the main button, unless another question of the same card or box was opened after it.
const confirmClass = (item, name) => (item.asking && item.primary !== name ? "btn secondary" : "btn");

// AGE-T01: in the box of an app, an open confirmation tells the box, as the questions of acp.js do: only the last one has the main button.
function useQuestion(onAsking, name, shown) {
  useEffect(() => {
    if (!shown || !onAsking) return undefined;
    onAsking((list) => [...list, name]);
    return () => onAsking((list) => list.filter((item) => item !== name));
  }, [name, shown]);
}

const asError = (failure) => (failure instanceof ApiError ? failure : new ApiError({ message: String(failure) }));

function settingText(text) {
  return String(text).split(/(GEMINI_API_KEY|OPENAI_API_KEY)/g).map((part) => {
    if (part !== "GEMINI_API_KEY" && part !== "OPENAI_API_KEY") return part;
    const provider = part === "GEMINI_API_KEY" ? "GEMINI" : "OPENAI";
    return html`<span class="apps-key-name">${provider}_<wbr />API_<wbr />KEY</span>`;
  });
}

function consoleErrorText(error) {
  if (!error) return "";
  if (error.code === "console_already_open") return t("ext.apps.console.already_open");
  if (error.code === "launch_disabled") return t("ext.apps.console.launch_disabled");
  if (error.code === "launch_unsupported") return t("ext.apps.console.launch_unsupported");
  if (error.code === "effect_not_authorized") return t("ext.apps.console.effect_not_authorized");
  if (error.code === "console_unanswered") return t("ext.apps.console.poll_lost");
  return errorText(error);
}

function CopyBlock({ label, text, scope, statusText }) {
  const [copied, setCopied] = useState("");
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied("ok");
    } catch (_) {
      setCopied("failed");
    }
  }
  return html`<div class="apps-snippet">
    ${label && html`<p class="apps-snippet-label">${label}</p>`}
    <pre class="data">${settingText(text)}</pre>
    <div class="apps-actions">
      <button type="button" class="btn secondary small" ...${helpFor("apps.copy", { scope })} onClick=${copy}>${t("ext.apps.copy")}</button>
      <${Help} topic="apps.copy" compact=${true} scope=${scope} />
      <span class="apps-status-line muted" role="status" aria-live="polite">
        ${copied === "ok" ? (statusText || t("ext.apps.copy.copied")) : copied === "failed" ? t("ext.apps.copy.failed") : ""}
      </span>
    </div>
  </div>`;
}

function technicalPlanFor(item, action, setupStatus) {
  const plan = action?.step ? setupStatus?.plans?.[item.id]?.[action.step] : null;
  const commandText = (Array.isArray(plan?.command) && plan.command.length ? plan.command.join(" ") : null)
    || item.technicalCommand || action?.commandText || null;
  const source = plan?.source || item.technicalSource || action?.source || null;
  const sourceDate = plan?.source_date || item.technicalSourceDate || action?.sourceDate || null;
  return { commandText, source, sourceDate };
}

function ConsoleOutcome({ ranStep, result, label, activation = null }) {
  const outcome = consoleOutcome(ranStep, result, result?.recheckRow || null, label, activation);
  if (!outcome) return null;
  const statusClass = outcome.tone === "ok"
    ? "message ok apps-status-line"
    : outcome.tone === "error"
      ? "message error apps-status-line"
      : "apps-notice apps-status-line";
  return html`<div class="apps-step-group">
    <p class=${statusClass} role=${outcome.tone === "error" ? "alert" : "status"}>${outcome.text}</p>
    ${outcome.detailsText && html`<details class="apps-tech-details">
      <summary>${t("ext.apps.details")}</summary>
      <div class="apps-tech-body">
        <p class="apps-step-text muted">${outcome.detailsText}</p>
      </div>
    </details>`}
  </div>`;
}

function ConsoleStep({ item, action, allowLaunch, consoleSupported, token, onDone, busyAny, onBusyChange, setupStatus = null, compact = false, showTechnical = true, onOutcome = null, activation = null, onAsking = null }) {
  const [phase, setPhase] = useState("idle"); // idle | confirm | running | checking
  const [result, setResult] = useState(null);
  const [ranStep, setRanStep] = useState(null);   // EXA-T05: the step that was launched, whatever the row says afterwards
  const [error, setError] = useState(null);
  const confirmRef = useRef(null);

  useEffect(() => {
    if (phase === "confirm" && confirmRef.current) confirmRef.current.focus();
  }, [phase]);

  // ARR2-T05: the server answers 202 «open» at once; this polls the console state until it closes.
  const [consoleId, setConsoleId] = useState(null);
  const finishRef = useRef(null);
  finishRef.current = async (state) => {
    setConsoleId(null);
    try {
      if (state.state === "closed") {
        setPhase("checking");
        let updatedRow = null;
        try {
          updatedRow = await onDone();
        } catch (_) {
          updatedRow = null;
        }
        const finalResult = { ...state, recheckRow: updatedRow || null };
        setResult(finalResult);
        if (onOutcome) onOutcome({ ranStep, result: finalResult });
      } else {
        setError(state.state === "unanswered" ? new ApiError({ code: "console_unanswered" })
          : new ApiError({ code: "console_failed", message: t("ext.apps.console.poll_failed") }));
      }
    } finally {
      onBusyChange(false);
      setPhase("idle");
    }
  };

  useEffect(() => {
    if (!consoleId) return undefined;
    let stopped = false;
    let unanswered = 0;   // polls sent since the last answer, so a service that stays silent counts as one that fails
    const timer = setInterval(async () => {
      if (unanswered >= CONSOLE_POLL_MISSES) {
        stopped = true;
        clearInterval(timer);
        finishRef.current({ state: "unanswered" });
        return;
      }
      unanswered += 1;
      try {
        const state = await apiGet("/gui/api/setup/console", token);
        if (stopped) return;
        unanswered = 0;
        if (state.console_id === consoleId && state.state === "open") return;
        stopped = true;
        clearInterval(timer);
        finishRef.current(state.console_id === consoleId ? state : { state: "failed" });
      } catch (_) {
        // A loose missed poll is not an error: the next one reads the same state.
      }
    }, CONSOLE_POLL_MS);
    return () => { stopped = true; clearInterval(timer); };
  }, [consoleId, token]);

  async function launch() {
    setRanStep(action.step);
    setPhase("running");
    onBusyChange(true);
    setError(null);
    setResult(null);
    try {
      const answer = await apiPost("/gui/api/setup/console", token, { id: item.id, step: action.step, language: currentLanguage() });
      if (answer.console_id) {
        setConsoleId(answer.console_id);
        return;
      }
      setPhase("checking");
      let updatedRow = null;
      try {
        updatedRow = await onDone();
      } catch (_) {
        updatedRow = null;
      }
      const finalResult = { ...answer, recheckRow: updatedRow || null };
      setResult(finalResult);
      if (onOutcome) onOutcome({ ranStep: action.step, result: finalResult });
    } catch (failure) {
      setError(asError(failure));
    }
    onBusyChange(false);
    setPhase("idle");
  }

  const canOpen = allowLaunch && consoleSupported;
  const scopeId = item.id + (compact ? "-quick" : "");
  const confirming = canOpen && (phase === "confirm" || (phase === "running" && !consoleId));
  useQuestion(onAsking, "confirm-" + scopeId, confirming);
  const tech = technicalPlanFor(item, action, setupStatus);
  const summary = doItForMeSummary(item.id, action.step, item.label);
  const sourceHref = safeHttpsUrl(tech.source);
  return html`<div class=${compact ? "apps-console-inline" : "apps-step"}>
    ${!compact && html`<p class="apps-step-title">${action.title}</p>
    <p class="apps-step-text">${action.detail}</p>`}
    ${!canOpen && html`
      <p class="apps-status-line muted">${!allowLaunch
        ? t("ext.apps.console.disabled")
        : t("ext.apps.console.windows_only")}</p>`}
    ${canOpen && phase === "idle" && html`<div class="apps-actions">
      <button type="button" class=${actionClass(item, "console")} disabled=${busyAny} ...${helpFor("apps.open_console", { scope: scopeId })}
        onClick=${() => { setError(null); setResult(null); setPhase("confirm"); }}>${busyAny ? t("ext.apps.console.other_open_button") : t("ext.apps.do_it_for_me")}</button>
      <${Help} topic="apps.open_console" compact=${true} scope=${scopeId} />
    </div>`}
    ${confirming && html`<div class="apps-confirm" role="group" aria-label=${t("ext.apps.console.confirm_label", { name: item.label })}>
      <p class="apps-confirm-summary">${summary}</p>
      <div class="apps-actions">
        <button type="button" class=${confirmClass(item, "confirm-" + scopeId)} ref=${confirmRef} data-help-exempt="confirm" disabled=${phase === "running"} onClick=${launch}>
          ${phase === "running" ? t("ext.apps.do_it.running") : t("ext.apps.do_it.confirm")}
        </button>
        <button type="button" class="btn secondary" data-help-exempt="confirm" disabled=${phase === "running"}
          onClick=${() => setPhase("idle")}>${t("ext.apps.cancel")}</button>
      </div>
    </div>`}
    ${canOpen && phase === "running" && consoleId && html`<p class="message apps-status-line" role="status">
      ${t("ext.apps.console.waiting")}
    </p>`}
    ${canOpen && phase === "checking" && html`<p class="message apps-status-line" role="status">
      ${t("ext.apps.console.rechecking")}
    </p>`}
    ${showTechnical && tech.commandText && html`<details class="apps-tech-details" open=${!canOpen || Boolean(error)}>
      <summary>${t("ext.apps.console.technical_details")}</summary>
      <div class="apps-tech-body">
        <${CopyBlock} label=${t(canOpen ? "ext.apps.console.official_command" : "ext.apps.console.official_command_terminal")} text=${tech.commandText} scope=${scopeId + "-techcmd"} />
        ${tech.source && html`<p class="apps-step-text muted">${t("ext.apps.console.source")}: ${sourceHref
          ? html`<a href=${sourceHref}>${tech.source}</a>` : tech.source}${tech.sourceDate ? ` (${tech.sourceDate})` : ""}</p>`}
      </div>
    </details>`}
    ${result && html`<${ConsoleOutcome} ranStep=${ranStep} result=${result} label=${item.label} activation=${activation} />`}
    ${showSignInAfterConsole(ranStep, result) && html`<p class="apps-step-text">${t("ext.apps.install.sign_in_yourself")}</p>`}
    ${error && html`<p class="message error apps-status-line" role="alert">${consoleErrorText(error)}</p>`}
  </div>`;
}

function GuideMePanel({ item, action = null, token, setupStatus = null, onRecheck, scopePrefix = "" }) {
  const [open, setOpen] = useState(false);
  const [stepIndex, setStepIndex] = useState(0);
  const [checking, setChecking] = useState(false);
  const [resolved, setResolved] = useState(false);
  const [error, setError] = useState(null);

  const guide = guideMeView({ ...item, action: action || item.action }, setupStatus);
  const scopeId = `${scopePrefix}${item.id}`;
  const helpHref = guide.helpUrl || helpUrlFor(item.id, setupStatus);

  if (item.id === "ollama" && action?.kind === "guide") {
    return html`<div class="apps-guide-wrap"><a class=${item.primary === "guide" ? "btn" : "btn secondary"} href=${helpHref} ...${helpFor("apps.guide_me", { scope: scopeId })}>${t("ext.apps.guide_me")}</a></div>`;
  }

  function startGuide() {
    setStepIndex(0);
    setResolved(false);
    setError(null);
    setOpen(true);
  }

  async function nextStep() {
    if (checking) return;
    setChecking(true);
    setError(null);
    try {
      const updated = await onRecheck();
      const nowOk = Boolean(updated && (updated.available === true
        || (guide.step === "install" && updated.installed === true && updated.missing_step !== "install")
        || (guide.step === "notice" && updated.notice_accepted === true)));
      if (nowOk) {
        setResolved(true);
        setStepIndex(guide.steps.length);
      } else {
        setStepIndex((idx) => Math.min(idx + 1, guide.steps.length));
      }
    } catch (failure) {
      setError(asError(failure));
    } finally {
      setChecking(false);
    }
  }

  return html`<div class="apps-guide-wrap">
    ${!open && html`<div class="apps-actions">
      <button type="button" class=${item.primary === "guide" ? "btn" : "btn secondary"} ...${helpFor("apps.guide_me", { scope: scopeId })} onClick=${startGuide}>
        ${t("ext.apps.guide_me")}
      </button>
      <${Help} topic="apps.guide_me" compact=${true} scope=${scopeId} />
    </div>`}
    ${open && html`<div class="apps-guide" role="region" aria-label=${t("ext.apps.guide.title")}>
      <p class="apps-guide-head"><strong>${t("ext.apps.guide.title")}</strong></p>
      ${stepIndex < guide.steps.length ? html`
        <p class="apps-guide-count muted">${t("ext.apps.guide.step_of", { current: stepIndex + 1, total: guide.steps.length })}</p>
        <p class="apps-guide-step">${guide.steps[stepIndex]}</p>
        <div class="apps-actions">
          <button type="button" class=${actionClass(item, "guide")} disabled=${checking} ...${helpFor("apps.guide_next", { scope: scopeId })} onClick=${nextStep}>
            ${checking ? t("ext.apps.guide.checking") : t("ext.apps.guide.next")}
          </button>
          <${Help} topic="apps.guide_next" compact=${true} scope=${scopeId} />
          <button type="button" class="btn secondary" data-help-exempt="confirm" disabled=${checking} onClick=${() => setOpen(false)}>
            ${t("ext.apps.guide.close")}
          </button>
        </div>
      ` : html`
        ${resolved || item.available
          ? html`<p class="message ok apps-status-line" role="status">${t("ext.apps.guide.resolved")}</p>`
          : html`<p class="apps-step-text">${t("ext.apps.guide.unresolved")}</p>`}
        <div class="apps-actions">
          ${!(resolved || item.available) && helpHref && html`
            <a class="btn secondary" href=${helpHref} ...${helpFor("apps.where_to_ask", { scope: scopeId })}>${t("ext.apps.where_to_ask")}</a>
            <${Help} topic="apps.where_to_ask" compact=${true} scope=${scopeId} />
          `}
          <button type="button" class="btn secondary" data-help-exempt="confirm" onClick=${() => setOpen(false)}>
            ${t("ext.apps.guide.close")}
          </button>
        </div>
      `}
      ${error && html`<p class="message error apps-status-line" role="alert">${errorText(error)}</p>`}
    </div>`}
  </div>`;
}

function MissingStep({ item, allowLaunch, consoleSupported, token, onRecheck, onConsoleDone = null, onConsoleOutcome = null, busyAny, onBusyChange, setupStatus = null, onAsking = null }) {
  const action = item.action;
  if (!action) {
    if (!canShowAllReady(item)) return null;
    return html`<p class="apps-status-line message ok">${t("ext.apps.all_ready")}</p>`;
  }
  if (action.kind === "acp_install" || action.kind === "acp_probe") return null;   // ACP-T04: the card draws them (acp.js)
  if (action.kind === "guide") {
    return html`<div class="apps-step-group">
      <${GuideMePanel} item=${item} action=${action} token=${token} setupStatus=${setupStatus} onRecheck=${onRecheck} scopePrefix="details-" />
    </div>`;
  }
  if (action.kind === "console") {
    const serverActivation = item.serverActivation !== undefined ? item.serverActivation : (item.activation || null);
    return html`<div class="apps-step-group">
      <${ConsoleStep} item=${item} action=${action} allowLaunch=${allowLaunch} consoleSupported=${consoleSupported}
        token=${token} onDone=${onConsoleDone || onRecheck} busyAny=${busyAny} onBusyChange=${onBusyChange} setupStatus=${setupStatus} showTechnical=${true} onOutcome=${onConsoleOutcome} activation=${serverActivation} onAsking=${onAsking} />
      <${GuideMePanel} item=${item} action=${action} token=${token} setupStatus=${setupStatus} onRecheck=${onRecheck} scopePrefix="details-" />
    </div>`;
  }
  if (action.kind === "advanced_only") {   // SIM-T03: simple mode, no lines to paste and no «Copiar»
    return html`<div class="apps-step">
      <p class="apps-step-title">${action.title}</p>
      <p class="apps-step-text apps-advanced-step">${action.text}<${Help} topic="apps.advanced_step" compact=${true} scope=${item.id} /></p>
    </div>`;
  }
  if (action.kind === "key") {
    return html`<div class="apps-step">
      <p class="apps-step-title">${action.title}</p>
      <p class="apps-step-text">${settingText(action.detail)}</p>
    </div>`;
  }
  if (action.kind === "enable_executor") {   // EJE-T02: the button is in the activation panel of the card
    return html`<div class="apps-step">
      <p class="apps-step-title">${item.activation && item.activation.state === "paused" ? item.activation.label : action.title}</p>
      <p class="apps-notice">${action.notice}</p>
      ${action.manualText && html`<p class="apps-step-text muted">${action.manualText}</p>`}
    </div>`;
  }
  if (action.kind === "enable_model") {
    return html`<div class="apps-step">
      <p class="apps-step-title">${action.title}</p>
      <p class="apps-step-text">${action.detail}</p>
      <${CopyBlock} label=${t("ext.apps.in_file", { file: action.file })} text=${action.line} scope=${item.id + "-enable"} />
    </div>`;
  }
  return html`<div class="apps-step">
    <p class="apps-step-title">${action.title}</p>
    <p class="apps-step-text">${action.detail}</p>
  </div>`;
}

export function ProviderKeyForm({ item, token, open }) {
  const [key, setKey] = useState("");
  const [enableOpenAI, setEnableOpenAI] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [failure, setFailure] = useState(null);
  useEffect(() => {
    if (!open) { setKey(""); setEnableOpenAI(false); setFailure(null); }
  }, [open]);

  async function save(event) {
    event.preventDefault();
    if (!key || saving) return;
    setSaving(true);
    setFailure(null);
    try {
      const body = { key };
      if (item.id === "openai" && enableOpenAI) body.enable_openai = true;
      await apiPut(`/gui/api/connections/${item.id}/key`, token, body);
      setKey("");
      setEnableOpenAI(false);
      setSaved(true);
    } catch (error) {
      setFailure(asError(error));
    } finally {
      setSaving(false);
    }
  }

  return html`<form class="apps-step apps-key-form" onSubmit=${save}>
    <label class="apps-step-title" for=${`apps-key-${item.id}`}>${t("ext.apps.key_form.label")}</label>
    <div class="apps-key-entry">
      <input id=${`apps-key-${item.id}`} type="password" autocomplete="new-password" value=${key}
        ...${helpFor("apps.provider_key", { scope: item.id })}
        onInput=${(event) => { setKey(event.currentTarget.value); setSaved(false); }} />
      <${Help} topic="apps.provider_key" compact=${true} scope=${item.id} />
    </div>
    <p class="apps-step-text">${t("ext.apps.key_form.storage")}</p>
    ${item.id === "openai" && html`<div class="apps-key-choice">
      <button type="button" class="btn secondary apps-key-toggle" role="checkbox" aria-checked=${enableOpenAI ? "true" : "false"}
        ...${helpFor("apps.enable_openai", { scope: item.id })}
        onClick=${() => setEnableOpenAI(!enableOpenAI)}>${t("ext.apps.key_form.enable_openai")}</button>
      <${Help} topic="apps.enable_openai" compact=${true} scope=${item.id} />
      <p class="apps-step-text">${t("ext.apps.key_form.enable_note")}</p>
    </div>`}
    <div class="apps-actions">
      <button type="submit" class=${actionClass(item, "key")} disabled=${saving || !key} ...${helpFor("apps.save_provider_key", { scope: item.id })}>
        ${saving ? t("ext.apps.key_form.saving") : t("ext.apps.key_form.save")}</button>
      <${Help} topic="apps.save_provider_key" compact=${true} scope=${item.id} />
    </div>
    ${saved && html`<p class="apps-status-line message ok" role="status">${t("ext.apps.key_form.saved")}</p>`}
    ${failure && html`<p class="apps-status-line message error" role="alert">${errorText(failure)}</p>`}
  </form>`;
}

// EJE-T02: «Activar» / «Desactivar» / «Revisar y activar» of one executor card. The note comes from the server and is drawn as text.
const postWith = (token) => (path, body) => apiPost(path, token, body);

function ActivationPanel({ item, token, onChanged, simple = false, onAsking = null }) {
  const view = item.activation;
  const [phase, setPhase] = useState("idle"); // idle | requesting | note | working
  const [note, setNote] = useState(null);
  const [request, setRequest] = useState(null);
  const [message, setMessage] = useState(null); // {ok, text}
  const confirmRef = useRef(null);
  const scope = item.id;
  useQuestion(onAsking, "confirm-activation", phase === "note");

  useEffect(() => {
    if (phase === "note" && confirmRef.current) confirmRef.current.focus();
  }, [phase]);

  async function openNote() {
    if (phase !== "idle") return;
    setMessage(null);
    setPhase("requesting");
    const outcome = await requestActivation({ executorId: item.id, post: postWith(token) });
    if (!outcome.ok) {
      setMessage({ ok: false, text: outcome.message });
      setPhase("idle");
      if (outcome.refresh || outcome.restart) onChanged(item.id);
      return;
    }
    setRequest(outcome.request);
    setNote(activationNote(outcome.request, item.id));
    setPhase("note");
  }

  function cancelNote() {
    setNote(null);
    setRequest(null);
    setPhase("idle");
  }

  async function accept() {
    if (phase !== "note") return;
    setPhase("working");
    const outcome = await activateExecutor({ token, executorId: item.id, post: postWith(token), request });
    setNote(null);
    setRequest(null);
    setPhase("idle");
    setMessage({ ok: outcome.ok, text: outcome.message });
    if (outcome.ok || outcome.refresh || outcome.restart) onChanged(item.id);
  }

  async function turnOff() {
    if (phase !== "idle") return;
    setMessage(null);
    setPhase("working");
    const outcome = await deactivateExecutor({ token, executorId: item.id, post: postWith(token) });
    setPhase("idle");
    setMessage({ ok: outcome.ok, text: outcome.message });
    if (outcome.ok || outcome.refresh) onChanged(item.id);
  }

  const busy = phase !== "idle";
  const can = (action) => view.actions.includes(action);
  return html`<div class="apps-step apps-activation">
    ${view.detail && html`<p class="apps-step-text apps-activation-detail">${view.detail}${view.state === "paused"
      ? html`<${Help} topic="apps.paused" compact=${true} scope=${scope} />` : ""}</p>`}
    ${phase !== "note" && (can("activate") || can("review") || can("deactivate")) && html`<div class="apps-actions">
      ${can("activate") && html`<button type="button" class=${actionClass(item, "activate")} disabled=${busy} ...${helpFor("apps.activate", { scope })}
        onClick=${openNote}>${phase === "requesting" ? t("ext.apps.activation.preparing") : t("ext.apps.activation.activate")}</button>
      <${Help} topic="apps.activate" compact=${true} scope=${scope} />`}
      ${can("review") && html`<button type="button" class=${actionClass(item, "activate")} disabled=${busy} ...${helpFor("apps.paused", { scope: scope + "-review" })}
        onClick=${openNote}>${phase === "requesting" ? t("ext.apps.activation.preparing") : simple ? t("ext.apps.step.resume") : t("ext.apps.activation.review_activate")}</button>`}
      ${!simple && can("deactivate") && html`<button type="button" class="btn secondary" disabled=${busy} ...${helpFor("apps.deactivate", { scope })}
        onClick=${turnOff}>${phase === "working" ? t("ext.apps.activation.deactivating") : t("ext.apps.activation.deactivate")}</button>
      <${Help} topic="apps.deactivate" compact=${true} scope=${scope} />`}
    </div>`}
    ${phase === "note" && note && html`<div class="apps-confirm apps-activation-note" role="group" aria-label=${note.title}>
      <p class="apps-step-title">${note.title}<${Help} topic="apps.activation_note" compact=${true} scope=${scope} /></p>
      ${note.lines.map((line, index) => html`<p key=${index} class="apps-step-text">${line}</p>`)}
      <div class="apps-actions">
        <button type="button" class=${confirmClass(item, "confirm-activation")} ref=${confirmRef} data-help-exempt="confirm" onClick=${accept}>${note.confirmLabel}</button>
        <button type="button" class="btn secondary" data-help-exempt="confirm" onClick=${cancelNote}>${t("ext.apps.cancel")}</button>
      </div>
    </div>`}
    ${phase === "working" && html`<p class="apps-status-line muted" role="status">${t("ext.apps.activation.working")}</p>`}
    ${message && html`<p class=${"message apps-status-line " + (message.ok ? "ok" : "error")} role=${message.ok ? "status" : "alert"}>${message.text}</p>`}
  </div>`;
}

// «Apagar todos»: above the list of executors, with its confirmation.
function StopAll({ token, onChanged }) {
  const [phase, setPhase] = useState("idle"); // idle | confirm | working
  const [message, setMessage] = useState(null);

  async function stop() {
    setPhase("working");
    const outcome = await stopAllExecutors({ token, post: postWith(token), confirm: async () => true });
    setPhase("idle");
    setMessage({ ok: outcome.ok, text: outcome.message });
    if (outcome.ok) onChanged();
  }

  return html`<div class="apps-stop-all">
    ${phase === "idle" && html`<div class="apps-actions">
      <button type="button" class="btn secondary" ...${helpFor("apps.stop_all")}
        onClick=${() => { setMessage(null); setPhase("confirm"); }}>${t("ext.apps.activation.stop_all.button")}</button>
      <${Help} topic="apps.stop_all" compact=${true} />
    </div>`}
    ${phase !== "idle" && html`<div class="apps-confirm" role="group" aria-label=${t("ext.apps.activation.stop_all.aria_label")}>
      <p>${stopAllConfirmText()}.</p>
      <div class="apps-actions">
        <button type="button" class="btn" data-help-exempt="confirm" disabled=${phase === "working"} onClick=${stop}>
          ${phase === "working" ? t("ext.apps.activation.stop_all.working") : t("ext.apps.activation.stop_all.confirm_button")}</button>
        <button type="button" class="btn secondary" data-help-exempt="confirm" disabled=${phase === "working"}
          onClick=${() => setPhase("idle")}>${t("ext.apps.cancel")}</button>
      </div>
    </div>`}
    ${message && html`<p class=${"message apps-status-line " + (message.ok ? "ok" : "error")} role=${message.ok ? "status" : "alert"}>${message.text}</p>`}
  </div>`;
}

function EffortCheckPanel({ item, models, token, onChecked }) {
  const [open, setOpen] = useState(false);
  const [model, setModel] = useState(models[0]);
  const [plan, setPlan] = useState(null);
  const [result, setResult] = useState(null);
  const [phase, setPhase] = useState("idle");
  const [stopping, setStopping] = useState(false);
  const [failure, setFailure] = useState(null);
  const requestId = useRef(0);
  const base = `/gui/api/executors/${encodeURIComponent(item.id)}/effort-check`;
  const scope = item.id;

  async function loadPlan(selected) {
    const current = ++requestId.current;
    setPlan(null);
    setResult(null);
    setFailure(null);
    setPhase("planning");
    try {
      const answer = await apiGet(`${base}?model=${encodeURIComponent(selected)}`, token);
      if (current === requestId.current) setPlan(answer);
    } catch (error) {
      if (current === requestId.current) setFailure(asError(error));
    } finally {
      if (current === requestId.current) setPhase("idle");
    }
  }

  async function run() {
    if (phase !== "idle" || !plan || plan.model !== model || !plan.levels?.length) return;
    setFailure(null);
    setResult(null);
    setPhase("approving");
    try {
      const request = await apiPost(base + "/approval", token, { model });
      const approvalId = request?.approval_id;
      if (!approvalId || request.plan?.sha256 !== plan.sha256) throw new Error(t("ext.apps.effort_check.plan_changed"));
      const approvalBase = `/gui/api/approvals/${encodeURIComponent(approvalId)}`;
      const challenge = await apiPost(approvalBase + "/challenge", token, {});
      if (!challenge?.code || (challenge.sha256 && challenge.sha256 !== plan.sha256)) {
        throw new Error(t("ext.apps.effort_check.plan_changed"));
      }
      await apiPost(approvalBase + "/decision", token, { code: challenge.code, decision: "approve" });
      setPhase("running");
      const answer = await apiPost(base + "/run", token, { model, approval_id: approvalId });
      setResult(answer);
    } catch (error) {
      setFailure(asError(error));
    } finally {
      setPhase("idle");
      setStopping(false);
    }
  }

  async function stop() {
    if (phase !== "running" || stopping) return;
    setStopping(true);
    try {
      await apiPost(base + "/stop", token, {});
    } catch (error) {
      setFailure(asError(error));
      setStopping(false);
    }
  }

  return html`<div class="apps-step apps-effort-check">
    <button type="button" class="btn secondary" disabled=${phase === "approving" || phase === "running"}
      ...${helpFor("apps.effort_check", { scope })}
      onClick=${() => { setOpen(!open); if (!open) loadPlan(model); else if (result) onChecked(); }}>${t("ext.apps.effort_check.open")}</button>
    <${Help} topic="apps.effort_check" compact=${true} scope=${scope} />
    ${open && html`<section class="apps-step" aria-label=${t("ext.apps.effort_check.title")}>
      <label for=${`effort-check-model-${scope}`}>${t("ext.apps.effort_check.model")}</label>
      <select id=${`effort-check-model-${scope}`} class="btn secondary" value=${model}
        disabled=${phase === "approving" || phase === "running"} ...${helpFor("apps.effort_check_model", { scope })}
        onChange=${(event) => { const selected = event.currentTarget.value; setModel(selected); loadPlan(selected); }}>
        ${models.map((name) => html`<option key=${name} value=${name}>${name}</option>`)}
      </select>
      <${Help} topic="apps.effort_check_model" compact=${true} scope=${scope} />
      ${phase === "planning" && html`<p role="status">${t("ext.apps.effort_check.planning")}</p>`}
      ${plan && html`<div class="apps-step-text">
        <p>${t("ext.apps.effort_check.levels", { levels: plan.levels.join(", ") })}</p>
        <p>${t("ext.apps.effort_check.runs", { runs: plan.runs })}</p>
        <p>${effortCheckQuota(plan)}</p>
        <p>${t("ext.apps.effort_check.note")}</p>
      </div>`}
      ${plan && plan.levels?.length > 0 && html`<div class="apps-actions">
        <button type="button" class=${actionClass(item, "effort")} disabled=${phase !== "idle"} ...${helpFor("apps.effort_check_run", { scope })}
          onClick=${run}>${t("ext.apps.effort_check.run", { runs: plan.runs })}</button>
        <${Help} topic="apps.effort_check_run" compact=${true} scope=${scope} />
      </div>`}
      ${plan && !plan.levels?.length && html`<p role="status">${t("ext.apps.effort_check.none")}</p>`}
      <div class="apps-actions">
        <button type="button" class="btn secondary" disabled=${phase !== "running" || stopping}
          ...${helpFor("apps.effort_check_stop", { scope })} onClick=${stop}>${t("ext.apps.effort_check.stop")}</button>
        <${Help} topic="apps.effort_check_stop" compact=${true} scope=${scope} />
      </div>
      ${phase === "approving" && html`<p role="status">${t("ext.apps.effort_check.approving")}</p>`}
      ${phase === "running" && html`<p role="status">${stopping ? t("ext.apps.effort_check.stopping") : t("ext.apps.effort_check.running")}</p>`}
      ${result && html`<div role="status">
        ${result.results.map((entry) => html`<p key=${entry.level}>${entry.level}: ${t(`ext.apps.effort_check.outcome.${entry.outcome}`)}</p>`)}
        ${result.stopped && html`<p>${t("ext.apps.effort_check.stopped")}</p>`}
      </div>`}
      ${failure && html`<p class="message error" role="alert">${errorText(failure)}</p>`}
    </section>`}
  </div>`;
}

// AGE-T01: one row of the connections: its checks, the step that is missing and its details. A card draws one row (ToolCard); the box
// of an app draws one per way (AgentCard). `box` has what the rows of one box share: the technical fold and the open questions.
function useToolRow({ item: given, composerOptions, onEffortChecked, allowLaunch, consoleSupported, token, onRowUpdated, onActivationChanged, onActivationsChanged, busyAny, onBusyChange, mode = "advanced", setupStatus = null, box = null }) {
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState(null);
  const [ownOpen, setOwnOpen] = useState(Boolean(given.defaultOpen));
  const { open, setOpen } = box || { open: ownOpen, setOpen: setOwnOpen };
  const [asking, setAsking] = useState([]);   // UX-T23: the questions open in the Codex ACP panel (acp.js); the last one has the main button
  const [consoleDone, setConsoleDone] = useState(null);
  const pendingChecks = useRef(0);
  const latestCheck = useRef(0);
  const item = asking.length ? { ...given, primary: asking[asking.length - 1], asking: true } : given;

  async function runChecking(work, current = () => true) {
    pendingChecks.current += 1;
    setChecking(true);
    setCheckError(null);
    try {
      const updated = await work();
      if (current()) onRowUpdated(updated);
      return updated;
    } catch (failure) {
      if (current()) setCheckError(asError(failure));
      return null;
    } finally {
      pendingChecks.current = Math.max(0, pendingChecks.current - 1);
      if (pendingChecks.current === 0) setChecking(false);
    }
  }

  async function runCheck({ force = false } = {}) {
    if (checking && !force) return null;
    const mine = ++latestCheck.current;
    return runChecking(async () => {
      const updated = await apiPost(`/gui/api/connections/${encodeURIComponent(item.id)}/check?retry=1`, token, {});   // GUI5-T54b: the person asked again
      if (mine === latestCheck.current && onActivationsChanged) await onActivationsChanged();
      return updated;
    }, () => mine === latestCheck.current);
  }

  function consoleRecheck() {
    return runCheck({ force: true });
  }

  function recheck() {
    setConsoleDone(null);
    return runCheck();
  }

  async function probe() {
    if (checking) return;
    await runChecking(() => apiPost(`/gui/api/connections/${encodeURIComponent(item.id)}/probe`, token, {}));
  }

  // ARR3-T07: a trust decision of the person. The server writes it, records it and tries the connection again.
  async function setTrust(button) {
    if (checking) return;
    await runChecking(() => apiPost(`/gui/api/connections/${encodeURIComponent(item.id)}/tls-trust`, token, { trust: button.trust }));
  }

  const simple = mode === "simple";
  const lined = simple || Boolean(box);   // the step is also outside the details: in the closed card, or in the line of its way
  const onAsking = box ? box.onAsking : null;
  const hasQuickConsole = item.action && item.action.kind === "console";
  const quickGuide = item.action?.kind === "guide" && item.simpleStep === "install";
  const serverActivation = item.serverActivation !== undefined ? item.serverActivation : (item.activation || null);
  // The step that the closed card already shows is repeated in Details with secondary buttons.
  const detailsItem = lined && (hasQuickConsole || quickGuide) && !given.asking ? { ...item, primary: "summary" } : item;
  const stepParts = () => html`
      ${hasQuickConsole && html`<div class="apps-simple-guided">
        <${ConsoleStep} item=${item} action=${item.action} allowLaunch=${allowLaunch} consoleSupported=${consoleSupported}
          token=${token} onDone=${consoleRecheck} busyAny=${busyAny} onBusyChange=${onBusyChange} setupStatus=${setupStatus}
          compact=${true} showTechnical=${false} onOutcome=${setConsoleDone} activation=${serverActivation} onAsking=${onAsking} />
        <${GuideMePanel} item=${item} action=${item.action} token=${token} setupStatus=${setupStatus} onRecheck=${recheck} scopePrefix="summary-" />
      </div>`}
      ${consoleDone && !hasQuickConsole && html`<${ConsoleOutcome} ranStep=${consoleDone.ranStep} result=${consoleDone.result} label=${item.label} activation=${serverActivation} />`}
      ${quickGuide && html`<div class="apps-simple-guided">
        <${GuideMePanel} item=${item} action=${item.action} token=${token} setupStatus=${setupStatus} onRecheck=${recheck} scopePrefix="summary-" />
      </div>`}
      ${!hasQuickConsole && item.action?.kind !== "guide" && item.simpleStep === "install" && html`<button type="button" class="btn secondary" ...${helpFor("apps.install_step", { scope: item.id })}
        onClick=${() => setOpen(true)}>${t("ext.apps.step.install")}</button>`}
      ${!hasQuickConsole && item.action?.kind !== "guide" && item.simpleStep === "install" && html`<${Help} topic="apps.install_step" compact=${true} scope=${item.id} />`}
      ${!hasQuickConsole && item.simpleStep === "signin" && html`<button type="button" class="btn secondary" ...${helpFor("apps.signin_step", { scope: item.id })}
        onClick=${() => setOpen(true)}>${t("ext.apps.step.signin")}</button>`}
      ${!hasQuickConsole && item.simpleStep === "signin" && html`<${Help} topic="apps.signin_step" compact=${true} scope=${item.id} />`}
      ${item.simpleStep === "check" && html`<button type="button" class="btn secondary" ...${helpFor("apps.details", { scope: item.id + "-step" })}
        onClick=${() => setOpen(true)}>${t("ext.apps.step.check")}</button>`}
      ${item.simpleStep === "check" && html`<${Help} topic="apps.details" compact=${true} scope=${item.id + "-step"} />`}
      ${item.simpleStep === "probe" && item.acp && html`<${AcpProbeButton} token=${token} problem=${item.acp.problem} onRowUpdated=${onRowUpdated} onChanged=${onActivationChanged} />`}
      ${["activate", "resume"].includes(item.simpleStep) && item.activation && html`<${ActivationPanel} item=${item}
        token=${token} onChanged=${onActivationChanged} simple=${simple} onAsking=${onAsking} />`}
      ${box && item.timedOut && html`<div class="apps-actions">
        <button type="button" class=${actionClass(item, "retry")} disabled=${checking || item.checking} ...${helpFor("apps.recheck", { scope: item.id + "-step" })}
          onClick=${recheck}>${checking || item.checking ? t("ext.apps.checking") : t("ext.apps.retry")}</button>
        <${Help} topic="apps.recheck" compact=${true} scope=${item.id + "-step"} />
      </div>
      ${checkError && html`<p class="message error apps-status-line" role="alert">${errorText(checkError)}</p>`}`}`;
  const detailParts = () => html`
        <dl class="apps-facts">
          ${item.acp ? item.acp.facts.map((fact) => html`<dt key=${"t" + fact.id}>${fact.label}</dt><dd key=${"d" + fact.id}>${fact.value}</dd>`) : html`
          <dt>${t("ext.apps.field.installed")}</dt><dd>${item.installed}</dd>
          <dt>${t("ext.apps.field.version")}</dt><dd>${item.version}</dd>
          <dt>${t("ext.apps.field.session")}</dt><dd>${settingText(item.session)}</dd>
          <dt>${t("ext.apps.field.status")}</dt><dd>${item.enabled}</dd>
          <dt>${t("ext.apps.field.permissions")}</dt><dd>${item.permissions}</dd>`}
          ${item.quota.length > 0 && html`<dt>${t("ext.apps.field.quota")}</dt><dd class="apps-quota">${item.quota.map((line) => html`<span key=${line}>${line}</span>`)}</dd>`}
          ${item.reasonText && html`<dt>${t("ext.apps.field.reason")}</dt><dd>${item.reasonText}</dd>`}
          <dt>${t("ext.apps.field.checked")}</dt><dd>${item.checkedAt ? fmtDate(item.checkedAt) : t("ext.apps.no_date")}</dd>
        </dl>
        ${item.warning && html`<p class="apps-notice" role="status">${item.warning}</p>`}
        ${!item.activationPending && !(item.activation && item.activation.state === "active") && html`<${MissingStep} item=${detailsItem} allowLaunch=${allowLaunch}
          consoleSupported=${consoleSupported} token=${token} onRecheck=${recheck} onConsoleDone=${consoleRecheck} onConsoleOutcome=${setConsoleDone} busyAny=${busyAny} onBusyChange=${onBusyChange} setupStatus=${setupStatus} onAsking=${onAsking} />`}
        ${!lined && consoleDone && item.action?.kind !== "console" && html`<${ConsoleOutcome} ranStep=${consoleDone.ranStep} result=${consoleDone.result} label=${item.label} activation=${serverActivation} />`}
        ${["gemini", "openai"].includes(item.id) && html`<${ProviderKeyForm} item=${item} token=${token} open=${open} />`}
        ${item.activation && ["ready", "active", "paused"].includes(item.activation.state) && !(lined && ["activate", "resume"].includes(item.simpleStep)) && html`<${ActivationPanel} item=${item}
          token=${token} onChanged=${onActivationChanged} onAsking=${onAsking} />`}
        ${effortCheckModels(item, composerOptions).length > 0 && html`<${EffortCheckPanel} item=${item}
          models=${effortCheckModels(item, composerOptions)} token=${token} onChecked=${onEffortChecked} />`}
        ${item.acp && html`<${AcpPanel} item=${item} token=${token} onRowUpdated=${onRowUpdated} onChanged=${onActivationChanged} onAsking=${onAsking || setAsking}
          probeOutside=${lined && item.simpleStep === "probe"} />`}
        ${item.executable && html`<${ExecutableChoice} item=${item} token=${token} onRowUpdated=${onRowUpdated}
          onActivationsChanged=${onActivationsChanged || (() => onActivationChanged(item.id))} />`}
        ${(item.tlsFix || item.tlsRevert) && html`<div class="apps-step apps-tls">
          <p class="apps-step-text">${item.tlsFix
            ? t("ext.apps.tls.system_store")
            : t("ext.apps.tls.revert")}</p>
          <div class="apps-actions">
            ${item.tlsFix && html`<button type="button" class=${actionClass(item, "tls")} disabled=${checking} ...${helpFor("apps.tls_fix", { scope: item.id })}
              onClick=${() => setTrust(item.tlsFix)}>${item.tlsFix.label}</button>`}
            ${item.tlsRevert && html`<button type="button" class="btn secondary" disabled=${checking} ...${helpFor("apps.tls_fix", { scope: item.id + "-revert" })}
              onClick=${() => setTrust(item.tlsRevert)}>${item.tlsRevert.label}</button>`}
            <${Help} topic="apps.tls_fix" compact=${true} scope=${item.id} />
          </div>
        </div>`}
        ${checkError && html`<p class="message error apps-status-line" role=${box && item.timedOut ? null : "alert"}>${errorText(checkError)}</p>`}
        ${item.checkFailed && !checkError && html`<p class="message error apps-status-line" role="alert">${t("ext.apps.check_failed")}</p>`}
        <div class="apps-card-foot">
          <button type="button" class="btn secondary" disabled=${checking || item.checking} ...${helpFor("apps.recheck", { scope: item.id })}
            onClick=${recheck}>${checking || item.checking ? t("ext.apps.checking") : item.timedOut ? t("ext.apps.retry") : t("ext.apps.recheck")}</button>
          <${Help} topic="apps.recheck" compact=${true} scope=${item.id} />
          ${item.canProbe && html`<button type="button" class="btn secondary" disabled=${checking || item.checking} ...${helpFor("apps.probe", { scope: item.id })}
            onClick=${probe}>${checking ? t("ext.apps.probing") : t("ext.apps.probe")}</button>
          <${Help} topic="apps.probe" compact=${true} scope=${item.id} />`}
        </div>`;
  const chipPart = () => html`<${StatusChip} status=${item.chip.status} labels=${chipLabels(item.chip)} variant="inline" />`;
  return { item, open, setOpen, step: stepParts, details: detailParts, chip: chipPart };
}

function ToolCard(props) {
  const { item, open, setOpen, step, details, chip } = useToolRow(props);
  const simple = props.mode === "simple";
  return html`<li class="apps-card">
    ${simple && html`<div class="apps-simple-summary">
      <strong class="apps-card-name">${item.label}</strong>
      <span class="apps-simple-state">${item.simpleState}</span>
      ${item.simpleQuota && html`<span class="apps-simple-quota">${item.simpleQuota}</span>`}
      ${defaultModelEffort(item, props.composerOptions) && html`<span class="apps-simple-default">${defaultModelEffort(item, props.composerOptions)}</span>`}
      ${step()}
    </div>`}
    <details class="apps-card-details" open=${open} onToggle=${(event) => setOpen(event.currentTarget.open)}>
      <summary class="apps-card-summary" id=${"apps-card-" + item.id} ...${simple ? helpFor("apps.details", { scope: item.id }) : {}}>
        ${simple && t("ext.apps.details")}
        ${!simple && html`<span class="apps-card-head">
          <strong class="apps-card-name">${item.label}</strong>
          ${chip()}
        </span>`}
        ${!simple && item.missingLine && html`<span class="apps-card-missing">${item.missingLine}</span>`}
      </summary>
      <div class="apps-card-body">${details()}</div>
    </details>
    ${simple && html`<${Help} topic="apps.details" compact=${true} scope=${item.id} />`}
  </li>`;
}

// USO-T21: what the box says when its pause was lifted: how many jobs waited for the app, never which ones.
function pauseLiftedText({ held_tasks: count }) {
  if (!count) return t("ext.apps.box.pause_lifted_none");
  return count === 1 ? t("ext.apps.box.pause_lifted_one") : t("ext.apps.box.pause_lifted_many", { count });
}

// AGE-T01: one app in one box. Each row of the box keeps its own state, permission and button; the box shares only the technical fold
// and the main button, which goes to the last open question. The rows of a box never change while it is mounted (`box.key`).
function AgentCard({ box, startOpen, onService, ...shared }) {
  const [tech, setTech] = useState(false);
  const [openingApp, setOpeningApp] = useState(false);
  const [openNote, setOpenNote] = useState(null);   // {ok, text} of the last "Open app"
  const [pauseNote, setPauseNote] = useState(null);   // {ok, text} of the last "Lift pause"
  async function onLiftPause(id) {
    setPauseNote(null);
    try {
      const answer = await apiPost(`/gui/api/connections/${encodeURIComponent(id)}/lift-pause`, shared.token, {});
      if (answer.connection) shared.onRowUpdated(answer.connection);
      else await shared.onActivationChanged(id);   // lifted, but the server could not read the app: the page reads it again
      setPauseNote({ ok: true, text: pauseLiftedText(answer) });
    } catch (_) {
      setPauseNote({ ok: false, text: t("ext.apps.box.pause_error") });   // the cause of the server is never shown
    }
  }
  async function onOpenApp(agentId) {
    if (openingApp) return;
    setOpeningApp(true);
    setOpenNote(null);
    try {
      await apiPost(`/gui/api/apps/${encodeURIComponent(agentId)}/open`, shared.token, {});
      setOpenNote({ ok: true, text: t("ext.apps.box.open_asked") });
    } catch (failure) {
      const error = asError(failure);
      const known = ["too_many_launches", "launch_disabled", "launch_unsupported", "app_not_found", "launch_failed", "effect_not_authorized"];
      setOpenNote({ ok: false, text: known.includes(error.code) ? t(`ext.apps.box.open_error.${error.code}`)
        : errorParts(error, { refused: "ext.apps.box.open_error.launch_failed" }).text });
    } finally {
      setOpeningApp(false);
    }
  }
  const [questions, setQuestions] = useState([]);   // {row, name} of each open question, in the order they were opened
  const question = questions[questions.length - 1] || null;
  // MOD-T12: `appModels` has a row for each app the server can ask for its models. An app that is not installed has nothing to read.
  const { appModels, onModelsRead } = shared;
  const here = box.items.filter((item) => item.way.kind !== "install");
  const source = here.find((item) => Object.hasOwn(appModels || {}, item.id))?.id;
  const entry = source && appModels[source];
  const [asked, setAsked] = useState(null);   // the last «Refresh»: its `state`, and `readAt` of the list there was
  async function onRefresh() {
    const say = (state) => setAsked({ state, readAt: entry.read_at });
    say("reading");
    try {
      const { apps } = await apiPost("/gui/api/connections/models/refresh", shared.token, { app: source });
      onModelsRead(source, apps[source]);
      say("answered");
    } catch (_) {
      say("failed");
    }
  }
  const newer = asked?.readAt !== entry?.read_at;   // the answer may come before its reading ends
  const reader = entry && { entry, grouped: source === "antigravity_cli", onRefresh, waits: asked?.state === "reading",
    failed: asked?.state === "failed" && !newer, updated: asked?.state === "answered" && newer };
  const modelsNote = !entry && here.some((item) => item.id === "claude_cli") ? t("ext.apps.box.models_families", { app: box.name }) : "";
  const askingOf = (row) => (update) => setQuestions((list) => {
    const mine = list.filter((entry) => entry.row === row).map((entry) => entry.name);
    const next = update(mine);
    return [...list.filter((entry) => entry.row !== row || next.includes(entry.name)),
      ...next.filter((name) => !mine.includes(name)).map((name) => ({ row, name }))];
  });
  const rows = new Map(box.items.map((item) => [item.id, useToolRow({ ...shared, item: boxItem(box, item, question),
    box: { open: tech, setOpen: setTech, onAsking: askingOf(item.id) } })]));
  return html`<${AgentBox} box=${box} mode=${shared.mode} models=${agentModels(box, shared.composerOptions)} reader=${reader} modelsNote=${modelsNote}
    defaults=${box.items.map((item) => defaultModelEffort(item, shared.composerOptions)).find(Boolean) || ""}
    rows=${rows} startOpen=${startOpen} tech=${tech} setTech=${setTech} onService=${onService}
    canOpenApp=${Boolean(shared.setupStatus) && shared.allowLaunch && shared.consoleSupported} openingApp=${openingApp} openNote=${openNote} onOpenApp=${onOpenApp}
    pauseNote=${pauseNote} onLiftPause=${onLiftPause} onPauseAsking=${box.pause ? askingOf(box.pause.id) : null} question=${question} />`;
}

// EXA-T17: «Choose file…» and «Remove chosen path» of one CLI card. The server opens the native file dialog the person answers
// and checks the file with «--version» before saving it; the body sent is always empty, so no path ever leaves this page.
function ExecutableChoice({ item, token, onRowUpdated, onActivationsChanged }) {
  const [phase, setPhase] = useState("idle"); // idle | choosing | clearing
  const [message, setMessage] = useState(null); // {ok, text}
  const view = item.executable;
  const scope = item.id;

  async function run(action) {
    if (phase !== "idle") return;
    setPhase(action === "pick" ? "choosing" : "clearing");
    setMessage(null);
    try {
      const answer = action === "pick"
        ? await apiPost(`/gui/api/connections/${encodeURIComponent(item.id)}/executable/pick`, token, {})
        : await apiPost(`/gui/api/connections/${encodeURIComponent(item.id)}/executable/clear`, token, {});
      if (answer && answer.connection) onRowUpdated(answer.connection);
      if (answer && answer.activation_paused === true) onActivationsChanged();
      setMessage(executableOutcome(answer, item.label));
    } catch (failure) {
      const error = asError(failure);
      setMessage({ ok: false, text: executableErrorText(error, item.label) || errorText(error) });
    } finally {
      setPhase("idle");
    }
  }

  const busy = phase !== "idle";
  return html`<div class="apps-step apps-executable">
    <p class="apps-step-text">${view.line}</p>
    <div class="apps-actions">
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("apps.choose_file", { scope })}
        onClick=${() => run("pick")}>${phase === "choosing" ? t("ext.apps.executable.choosing") : view.buttons[0].label}</button>
      <${Help} topic="apps.choose_file" compact=${true} scope=${scope} />
      ${view.buttons.length > 1 && html`<button type="button" class="btn secondary" disabled=${busy} ...${helpFor("apps.clear_file", { scope })}
        onClick=${() => run("clear")}>${phase === "clearing" ? t("ext.apps.executable.clearing") : view.buttons[1].label}</button>
      <${Help} topic="apps.clear_file" compact=${true} scope=${scope} />`}
    </div>
    ${message && html`<p class=${"message apps-status-line " + (message.ok ? "ok" : "error")} role=${message.ok ? "status" : "alert"}>${message.text}</p>`}
  </div>`;
}

const foldedCard = (item) => ({ ...item, defaultOpen: Boolean(item.defaultOpen) });

function RecipeSectionSlot({ mode, token }) {
  return html`<${RecipeSection} mode=${mode} token=${token} />`;
}

function InstallCatalogSection({ items, allowLaunch, consoleSupported, token, setupStatus, onRecheckRow, busyAny, onBusyChange }) {
  if (!items || items.length === 0) return null;
  return html`<section class="apps-section apps-catalog" aria-label=${t("ext.apps.catalog.title")}>
    <h4 id="apps-install-catalog">${t("ext.apps.catalog.title")}</h4>
    <${Help} topic="apps.install_catalog" compact=${true} />
    <p class="muted apps-catalog-lead">${t("ext.apps.catalog.lead")}</p>
    <ul class="apps-catalog-list">
      ${items.map((entry) => {
        const checkOne = () => onRecheckRow(entry.id);
        const sourceHref = safeHttpsUrl(entry.technicalSource);
        return html`<li key=${entry.id} class="apps-catalog-card">
          <div class="apps-catalog-head">
            <strong class="apps-card-name">${entry.label}</strong>
            <span class="apps-catalog-meta">${entry.priceLabel} · ${entry.accountLabel}</span>
          </div>
          <p class="apps-catalog-line">${entry.description}</p>
          <div class="apps-simple-guided">
            ${entry.action.kind === "console" && html`<${ConsoleStep} item=${entry} action=${entry.action} allowLaunch=${allowLaunch} consoleSupported=${consoleSupported}
              token=${token} onDone=${checkOne} busyAny=${busyAny} onBusyChange=${onBusyChange} setupStatus=${setupStatus}
              compact=${true} showTechnical=${false} />`}
            <${GuideMePanel} item=${entry} action=${entry.action} token=${token} setupStatus=${setupStatus} onRecheck=${checkOne} scopePrefix="catalog-" />
          </div>
          ${(entry.technicalCommand || entry.technicalSource) && html`<details class="apps-catalog-details">
            <summary>${t("ext.apps.details")}</summary>
            <div class="apps-catalog-tech">
              ${entry.technicalCommand && html`<${CopyBlock} label=${t("ext.apps.console.official_command")} text=${entry.technicalCommand} scope=${"catalog-" + entry.id} />`}
              ${entry.technicalSource && html`<p class="apps-step-text muted">${t("ext.apps.console.source")}: ${sourceHref
                ? html`<a href=${sourceHref}>${entry.technicalSource}</a>` : entry.technicalSource}${entry.technicalSourceDate ? ` (${entry.technicalSourceDate})` : ""}</p>`}
            </div>
          </details>`}
        </li>`;
      })}
    </ul>
  </section>`;
}

// UX-T28: the person chooses who prepares the drafts. The choice is saved at once; the server says what is in use.
// UX-T37: an app is only left marked for offices and projects: a press here writes that preference and nothing else. The section waits
// for the state of the apps (`ready`), so they do not push the models down when they arrive.
const DRAFT_MODEL_PATH = "/gui/api/settings/draft-model";

function DraftModelSection({ token, connections, busy, executors, ready, mode }) {
  const measured = busy ? "" : draftModelKey(connections);   // read once at the start and again when the checks end
  const [payload, setPayload] = useState(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState(null); // {ok, text, reading}
  const turn = useRef(0);          // a reading older than the last request paints nothing

  useEffect(() => {
    const mine = ++turn.current;
    apiGet(DRAFT_MODEL_PATH, token).then((value) => {
      if (mine !== turn.current) return;
      setPayload(value);
      setMessage((shown) => (shown?.reading ? null : shown));
    }, (failure) => {
      if (mine === turn.current) setMessage({ ok: false, reading: true, text: `${t("ext.apps.draft_model.read_failed")}: ${errorText(asError(failure))}` });
    });
    return () => { turn.current += 1; };
  }, [token, measured]);

  // `change` has the parts that change: { app }, { model } or both. Marking an app keeps the model that was saved.
  async function choose(change) {
    if (saving) return;
    setSaving(true);
    setMessage(null);
    try {
      const value = await apiPut(DRAFT_MODEL_PATH, token, change);
      turn.current += 1;           // a reading that is still on its way may be from before this change
      setPayload(value);
      setMessage({ ok: true, text: change.app ? t("ext.apps.draft_model.saved_app", { app: appName(change.app) }) : t("ext.apps.draft_model.saved") });
    } catch (failure) {
      const error = asError(failure);
      setMessage({ ok: false, text: `${t("ext.apps.draft_model.save_failed")} ${error.details?.reason ? draftReasonText(error.details.reason) : errorText(error)}` });
    } finally {
      setSaving(false);
    }
  }

  const view = ready ? draftModelView(payload, executors) : null;
  if (!view && !message) return null;
  const choices = (rows, label, part) => rows.length > 0 && html`<div class="apps-draft-choices" role="group" aria-label=${label}>
    ${rows.map((row) => html`<button key=${row.id} type="button" class="apps-draft-choice" aria-pressed=${row.checked ? "true" : "false"}
        disabled=${!row.usable} ...${helpFor("apps.draft_model")} onClick=${() => choose(part(row.id))}>
      <span class="apps-draft-mark" aria-hidden="true"></span>
      <span class="apps-draft-text">
        <strong>${row.name}</strong>
        <span class="muted">${row.origin}</span>
        ${row.place && html`<span>${row.place}</span>`}
        ${row.reasonText && html`<span class="apps-draft-reason">${row.reasonText}</span>`}
      </span>
    </button>`)}
  </div>`;
  const useModel = (model) => ({ model, app: null });
  return html`<section class="apps-section apps-draft-model" aria-label=${t("ext.apps.draft_model.title")}>
    <div class="apps-section-head">
      <h4>${t("ext.apps.draft_model.title")}</h4>
      <${Help} topic="apps.draft_model" compact=${true} />
    </div>
    <p class="apps-step-text">${t("ext.apps.draft_model.lead")}</p>
    <p class="muted apps-step-text">${t(modeKey("ext.apps.draft_model.where", mode))}</p>
    ${view && view.ignoredText && html`<p class="apps-notice" role="status">${view.ignoredText}</p>`}
    ${view && html`<p class="apps-step-text apps-draft-group"><strong>${t("ext.apps.draft_model.apps")}</strong>
        <span class="muted">${t("ext.apps.draft_model.mark_note")}</span></p>
      ${choices(view.apps, t("ext.apps.draft_model.apps"), (app) => ({ app }))}
      ${view.apps.length === 0 && connections && !busy && html`<p class="apps-step-text">${t("ext.apps.draft_model.no_apps")}</p>`}
      <p class="apps-step-text apps-draft-group"><strong>${t("ext.apps.draft_model.models")}</strong>
        <span class="muted">${t("ext.apps.draft_model.cloud_note")}</span></p>
      ${view.restText && html`<p class="apps-step-text">${view.restText}</p>`}
      ${choices(view.models, t("ext.apps.draft_model.models"), useModel)}
      ${view.off.length > 0 && html`<details class="apps-draft-off">
        <summary ...${helpFor("apps.draft_off")}>${view.offLabel}</summary>
        <${Help} topic="apps.draft_off" compact=${true} />
        ${choices(view.off, view.offLabel, useModel)}
      </details>`}`}
    ${view && view.clear === "app" && html`<div key="clear-app" class="apps-actions">
      <button type="button" class="btn secondary" disabled=${saving} ...${helpFor("apps.draft_app_clear")}
        onClick=${() => choose({ app: null })}>${t("ext.apps.draft_model.clear_app")}</button>
      <${Help} topic="apps.draft_app_clear" compact=${true} />
    </div>`}
    ${view && view.clear === "model" && html`<div key="clear-model" class="apps-actions">
      <button type="button" class="btn secondary" disabled=${saving} ...${helpFor("apps.draft_model_clear")}
        onClick=${() => choose(useModel(null))}>${t("ext.apps.draft_model.clear")}</button>
      <${Help} topic="apps.draft_model_clear" compact=${true} />
    </div>`}
    ${saving && html`<p class="apps-status-line muted" role="status">${t("ext.apps.draft_model.saving")}</p>`}
    ${message && html`<p class=${"message apps-status-line " + (message.ok ? "ok" : "error")} role=${message.ok ? "status" : "alert"}>${message.text}</p>`}
  </section>`;
}

export function AppsView({ token }) {
  const [connections, setConnections] = useState(null);
  const [setupStatus, setSetupStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [setupWarning, setSetupWarning] = useState(null);
  const [consoleBusy, setConsoleBusy] = useState(false);
  const [activations, setActivations] = useState(null);
  const [activationsLoaded, setActivationsLoaded] = useState(false);
  const [activationWarning, setActivationWarning] = useState(false);
  const [composerOptions, setComposerOptions] = useState(null);
  const [optionsWarning, setOptionsWarning] = useState(null);
  const [tab, setTab] = useState("apps");
  const [discovery, setDiscovery] = useState(null);   // EXA-T05
  const [updatedAt, setUpdatedAt] = useState(null);
  const [now, setNow] = useState(Date.now());
  const [checks, setChecks] = useState(null);   // UX-T23: what the page waits for (newChecks), null when nothing is pending
  const generation = useRef(0);
  const [answers, setAnswers] = useState(0);   // how many times the search card was answered on this page
  const [goTo, setGoTo] = useState(null);   // AGE-T01: {id} of the service a key button leads to
  const services = useRef(null);            // «Other services» of simple mode
  const searchTitle = useRef(null);
  const asked = useRef(0);          // UX-T23: the reads of the activations are numbered: an older one never replaces a newer one
  const shown = useRef(0);
  const known = useRef(false);      // the states on the screen come from an answer of the server

  function showActivations(turn, value) {
    if (turn < shown.current) return;
    shown.current = turn;
    known.current = true;
    setActivations(value);
    setActivationsLoaded(true);
    setActivationWarning(false);
  }

  // The read failed: the cards say what the connection says, with a notice.
  function activationsFailed(turn) {
    if (turn < shown.current) return;
    known.current = false;
    setActivations(null);
    setActivationsLoaded(true);
    setActivationWarning(true);
  }

  // Paints only while the load that asked is still the last one: an older answer, or its failure, changes nothing on the screen.
  const ofLoad = (mine) => (paint) => (value) => { if (mine === generation.current) paint(value); };

  const readOptions = () => {
    const current = ofLoad(generation.current);
    return apiGet("/gui/api/composer/options", token).then(current((value) => {
      setComposerOptions(value);
      setOptionsWarning(null);
    }), current((failure) => {
      setComposerOptions(null);
      setOptionsWarning(asError(failure));
    }));
  };

  // Paint what the server already knows, then check unmeasured or stale rows four at a time.
  // Each checking row updates by itself when its answer arrives.
  // UX-T23: the activations are asked at the same time as the list, so a measured card does not wait for the checks of the others;
  // until the new answer the previous states stay. They are read again after the checks, only when there was one.
  async function loadAll(force = false) {
    const mine = ++generation.current;
    const current = ofLoad(mine);
    const openedAt = new Date().toISOString();
    setLoading(true);
    setError(null);
    setSetupWarning(null);
    setOptionsWarning(null);
    setActivationWarning(false);
    if (!known.current) setActivationsLoaded(false);
    setChecks(newChecks(0));
    // Each block paints when its own answer arrives and fails with its own notice.
    apiGet("/gui/api/setup/status", token).then(current(setSetupStatus)).catch(current((failure) => setSetupWarning(asError(failure))));
    apiGet(DISCOVERY_PATH, token).then(current(setDiscovery)).catch(current(() => setDiscovery(null)));   // EXA-T05: reading the answer measures nothing
    const firstTurn = ++asked.current;
    const firstRead = apiGet("/gui/api/executors/activations", token)
      .then((value) => { current((states) => showActivations(firstTurn, states))(value); return true; }, () => false);
    let snapshot = null;
    try {
      snapshot = await apiGet("/gui/api/connections?cached=1", token);   // no detection and no quota read on the server
    } catch (failure) {
      current(setError)(asError(failure));
    }
    if (mine !== generation.current) return;
    const ids = snapshot ? rowsToCheck(snapshot, openedAt, force) : [];
    if (snapshot) setConnections(markRows(snapshot, ids, "checking"));   // each of these rows says «Checking…» until its answer
    setLoading(false);
    if (snapshot) setUpdatedAt(new Date());
    if (ids.length === 0) {
      readOptions();
      const answered = await firstRead;
      if (mine !== generation.current) return;
      if (!answered) activationsFailed(firstTurn);
      setChecks(null);
      return;
    }
    setChecks(newChecks(ids.length));
    await runRowChecks(ids, (id) => {
      current(() => setChecks((checks) => checkStarted(checks, id, Date.now())))();
      return apiPost(`/gui/api/connections/${encodeURIComponent(id)}/check`, token, {});
    }, {
      limit: 4,
      onDone: current((row) => mergeRow(row)),
      onFail: current((id) => setConnections((payload) => markRows(payload, [id], "failed"))),
      onEnd: current((id) => setChecks((checks) => checkAnswered(checks, id))),
    });
    if (mine !== generation.current) return;
    setChecks(known.current ? null : newChecks(0));   // the count is over; without any state yet, the page still waits for them
    apiGet("/gui/api/setup/status", token).then(current(setSetupStatus)).catch(() => {});
    readOptions();   // after the checks, so the server answers from the rows it just measured
    const turn = ++asked.current;
    try {
      const value = await apiGet("/gui/api/executors/activations", token);
      if (mine === generation.current) showActivations(turn, value);
    } catch (_) {
      if (mine === generation.current) activationsFailed(turn);
    }
    if (mine === generation.current) setChecks(null);
  }

  useEffect(() => { loadAll(); }, [token]);
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 60000); return () => clearInterval(timer); }, []);

  // MOD-T12: the server may still be reading the models of some app. The page asks again as js/renewing-read.js does, a few times and only
  // for what is known, and takes nothing but those models. An answer that is lost counts as one more time.
  const readingModels = Object.values(connections?.app_models || {}).some((entry) => entry?.reading);
  useEffect(() => {
    if (!readingModels) return undefined;
    let on = true, timer = null, left = RENEW_TRIES;
    const wait = () => { timer = setTimeout(again, RENEW_AGAIN_MS); };
    async function again() {
      const answer = await apiGet("/gui/api/connections?cached=1", token).catch(() => null);
      if (!on) return;
      left -= 1;
      setConnections((current) => ({ ...current, app_models: afterReading(current.app_models, answer?.app_models, left === 0) }));
      if (left > 0) wait();
    }
    wait();
    return () => { on = false; clearTimeout(timer); };
  }, [token, readingModels]);

  // UX-T23: an answer moves the search card and takes its button away. A focus that was lost with it goes to the title of the card.
  useEffect(() => {
    if (answers > 0 && (!document.activeElement || document.activeElement === document.body)) searchTitle.current?.focus();
  }, [answers]);

  // AGE-T01: the key button of a box: the place of that service opens, and the focus goes to its card.
  useEffect(() => {
    if (!goTo) return;
    if (services.current) services.current.open = true;
    document.getElementById("apps-card-" + goTo.id)?.focus();
  }, [goTo]);

  // EXA-T05: the PUT already brings the answer and the measured rows, so only what depends on them is read again.
  // UX-T23: after «Search once» the rows come without a measurement; the usual load checks them and shows the progress.
  async function handleAnswered(saved) {
    if (saved && saved.discovery) setDiscovery(saved.discovery);
    if (saved && Array.isArray(saved.connections) && saved.connections.some((row) => row?.measured === false)) {
      setAnswers((count) => count + 1);
      await loadAll();
      return;
    }
    if (saved && Array.isArray(saved.connections)) {
      generation.current += 1;   // UX-T23: these rows are newer than the ones a load may still be waiting for
      // AGE-T01: this answer may come without the table of the apps: the one of the page stays.
      setConnections((current) => ({
        ...current,
        ...(Array.isArray(saved.agents) ? { agents: saved.agents } : {}),
        ...(saved.app_models ? { app_models: saved.app_models } : {}),
        connections: saved.connections,
      }));
      setLoading(false);
      setChecks(null);
    }
    setAnswers((count) => count + 1);
    const mine = generation.current;
    const turn = ++asked.current;
    const [activationRes, setupRes, optionsRes] = await Promise.allSettled([
      apiGet("/gui/api/executors/activations", token),
      apiGet("/gui/api/setup/status", token),
      apiGet("/gui/api/composer/options", token),
    ]);
    if (mine !== generation.current) return;   // a newer load reads the three again
    if (activationRes.status === "fulfilled") {
      showActivations(turn, activationRes.value);
    } else {
      setActivationsLoaded(true);
      setActivationWarning(true);
    }
    if (setupRes.status === "fulfilled") setSetupStatus(setupRes.value);
    if (optionsRes.status === "fulfilled") setComposerOptions(optionsRes.value);
  }

  function mergeRow(updated) {
    if (!updated || !updated.id) return;
    setConnections((current) => {
      const prev = Array.isArray(current?.connections) ? current.connections : [];
      const exists = prev.some((row) => row.id === updated.id);
      const next = exists ? prev.map((row) => (row.id === updated.id ? updated : row)) : [...prev, updated];
      return { ...current, connections: next };   // AGE-T01: with the table of the apps, or the boxes would fall apart
    });
  }

  function handleRowUpdated(updated) {
    if (!updated || !updated.id) return;
    mergeRow(updated);
    apiGet("/gui/api/setup/status", token).then(setSetupStatus).catch(() => {});
  }

  // EJE-T02: after «Activar», «Desactivar» or «Apagar todos» the states are read again and the connection is measured again.
  async function handleActivationChanged(executorId) {
    const turn = ++asked.current;
    try {
      showActivations(turn, await apiGet("/gui/api/executors/activations", token));
    } catch (_) { /* the next «Actualizar» reads it again */ }
    if (!executorId) {
      loadAll();
      return;
    }
    try {
      handleRowUpdated(await apiPost(`/gui/api/connections/${encodeURIComponent(executorId)}/check`, token, {}));
    } catch (_) { /* the card keeps its last row */ }
  }

  // EXA-T17: a new program file pauses an active executor; only the states are read again (the card already has its row).
  function reloadActivations() {
    const turn = ++asked.current;
    return apiGet("/gui/api/executors/activations", token).then((value) => showActivations(turn, value)).catch(() => {});
  }

  async function recheckById(id) {
    try {
      const updated = await apiPost(`/gui/api/connections/${encodeURIComponent(id)}/check?retry=1`, token, {});
      handleRowUpdated(updated);
      await reloadActivations();
      return updated;
    } catch (_) {
      return null;
    }
  }

  const view = buildAppsView(connections, setupStatus, currentMode(), activations, activationsLoaded);
  // AGE-T01: the note and the answers of «Activate» say the name of an app this page does not know, never its id.
  useEffect(() => { view.executors.forEach((item) => rememberExecutorName(item.id, item.label)); }, [connections]);
  const busy = loading || (Array.isArray(connections?.connections) && connections.connections.some((row) => row.ui_state === "checking"));
  const mode = currentMode();
  const modelGroups = groupModelsByType(view.models, composerOptions);
  const tabs = mode === "simple" ? [] : [
      { id: "apps", label: t("ext.apps.tab.apps.advanced") },
      { id: "local", label: t("ext.apps.tab.local.advanced") },
      { id: "cloud", label: t("ext.apps.tab.cloud.advanced") },
    ];
  const selectedTab = tabs.find((item) => item.id === tab) || tabs[0];
  const items = tab === "apps" ? view.loose : tab === "local" ? modelGroups.localModels : modelGroups.cloudModels;
  // UX-T23: the wait and the notices, the apps, the search, the catalog and the rest. A search nobody answered yet is the first step.
  const searchFirst = Boolean(discovery) && isUnanswered(discovery);
  const searchCard = discovery && (searchFirst || !loading || connections) && html`<${DiscoveryCard} discovery=${discovery} mode=${mode} token=${token} onAnswered=${handleAnswered} titleRef=${searchTitle} />`;
  // AGE-T01: one box per app. Nothing asks for a step: the first box starts open and shows what a box holds.
  const boxesView = view.agents.map((box) => withBoxPause(box, connections?.connections));
  const calm = !busy && activationsLoaded && boxesView.every((box) => box.settled && !box.asks);
  const firstOpen = boxesView.findIndex((box) => !box.quiet);
  function goToService(id) {
    if (mode !== "simple") setTab(modelGroups.localModels.some((item) => item.id === id) ? "local" : "cloud");
    setGoTo({ id });
  }
  const handleModelsRead = (id, entry) => setConnections((current) => ({ ...current, app_models: { ...current.app_models, [id]: entry } }));
  const boxes = html`<p class="muted apps-app-and-model">${t("ext.apps.app_and_model")}</p>
    ${boxesView.length > 0 && html`<ul class="apps-boxes">${boxesView.map((box, index) => html`<${AgentCard} key=${box.key} box=${box} mode=${mode}
      startOpen=${calm && index === firstOpen} onService=${goToService} composerOptions=${composerOptions} onEffortChecked=${readOptions}
      appModels=${connections?.app_models} onModelsRead=${handleModelsRead}
      allowLaunch=${view.allowLaunch} consoleSupported=${view.consoleSupported} token=${token} setupStatus=${setupStatus}
      onRowUpdated=${handleRowUpdated} onActivationChanged=${handleActivationChanged} onActivationsChanged=${reloadActivations}
      busyAny=${consoleBusy} onBusyChange=${setConsoleBusy} />`)}</ul>`}`;
  const draftModel = html`<${DraftModelSection} token=${token} connections=${connections} busy=${busy} mode=${mode}
    executors=${view.executors} ready=${activationsLoaded && (Boolean(connections) || !loading)} />`;   // UX-T28
  const afterCards = html`
    ${!searchFirst && searchCard}
    ${!error && view.installCatalog.length > 0 && html`<${InstallCatalogSection} items=${view.installCatalog}
      allowLaunch=${view.allowLaunch} consoleSupported=${view.consoleSupported} token=${token} setupStatus=${setupStatus}
      onRecheckRow=${recheckById} busyAny=${consoleBusy} onBusyChange=${setConsoleBusy} />`}`;

  return html`<section class="apps-view" aria-label=${t("ext.apps.view")} aria-busy=${busy ? "true" : "false"}>
    ${mode !== "simple" && html`<div class="apps-head">
      <div class="apps-toolbar">
        <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("apps.refresh")} onClick=${() => loadAll(true)}>
          ${busy ? t("ext.apps.refreshing") : t("ext.apps.refresh")}
        </button>
        <${Help} topic="apps.refresh" compact=${true} />
        <a class="btn secondary" href="#concurrency" ...${helpFor("concurrency.view", { scope: "apps-link" })}>${t("ext.concurrency.link")}</a>
        <${Help} topic="concurrency.view" scope="apps-link" compact=${true} />
      </div>
    </div>`}
    ${mode === "simple" && html`<div class="apps-updated">
      <span>${t("ext.apps.updated_ago", { minutes: updatedAt ? Math.max(0, Math.floor((now - updatedAt.getTime()) / 60000)) : 0 })}</span>
      <button type="button" class="btn secondary" disabled=${busy} aria-label=${t("ext.apps.reload_aria")}
        ...${helpFor("apps.refresh")} onClick=${() => loadAll(true)}>↻</button>
      <${Help} topic="apps.refresh" compact=${true} />
    </div>`}
    ${checks && html`<${Wait} className="apps-wait" ...${checksWait(checks, Boolean(connections))} />`}
    ${error && html`<p class="message error" role="alert">${t("ext.apps.read_connections_failed")}: ${errorText(error)}</p>`}
    ${setupWarning && html`<p class="message" role="status">${t("ext.apps.read_templates_failed")}: ${errorText(setupWarning)}</p>`}
    ${activationWarning && html`<p class="message" role="status">${t("ext.apps.activation.fallback")}</p>`}
    ${optionsWarning && html`<p class="message" role="status">${t("ext.apps.read_options_failed")}: ${errorText(optionsWarning)}</p>`}
    ${!loading && !error && view.empty && html`<p class="muted">${t("ext.apps.empty")}</p>`}
    ${searchFirst && searchCard}
    ${view.empty && afterCards}
    ${!view.empty && html`
      ${mode !== "simple" && view.executors.length > 0 && view.canStopAll && html`<${StopAll} token=${token} onChanged=${() => handleActivationChanged(null)} />`}
      ${mode === "simple" && html`<section class="apps-section" aria-label=${t("ext.apps.tab.apps.simple")}>
        <h4>${t("ext.apps.tab.apps.simple")}</h4>
        ${boxes}
        ${view.loose.length > 0 && html`<ul class="apps-grid">${view.loose.map((item) => html`<${ToolCard} key=${item.id} item=${foldedCard(item)} mode=${mode}
          composerOptions=${composerOptions} onEffortChecked=${readOptions} allowLaunch=${view.allowLaunch}
          consoleSupported=${view.consoleSupported} token=${token} setupStatus=${setupStatus} onRowUpdated=${handleRowUpdated}
          onActivationChanged=${handleActivationChanged} onActivationsChanged=${reloadActivations}
          busyAny=${consoleBusy} onBusyChange=${setConsoleBusy} />`)}</ul>`}
        ${afterCards}
        <${AgentsSection} mode=${mode} token=${token} />
        <${RecipeSectionSlot} mode=${mode} token=${token} />
      </section>
      ${draftModel}
      <details class="apps-other-services" ref=${services}><summary ...${helpFor("apps.other_services")}>${t("ext.apps.other_services")}</summary>
        <section class="apps-section" aria-label=${t("ext.apps.other_local")}><h4>${t("ext.apps.other_local")}</h4>
          <ul class="apps-grid">${modelGroups.localModels.map((item) => html`<${ToolCard} key=${item.id} item=${foldedCard(item)} mode=${mode}
            composerOptions=${composerOptions} allowLaunch=${view.allowLaunch} consoleSupported=${view.consoleSupported}
            token=${token} setupStatus=${setupStatus} onRowUpdated=${handleRowUpdated} onActivationChanged=${handleActivationChanged}
            busyAny=${consoleBusy} onBusyChange=${setConsoleBusy} />`)}</ul></section>
        <section class="apps-section" aria-label=${t("ext.apps.other_cloud")}><h4>${t("ext.apps.other_cloud")}</h4>
          <ul class="apps-grid">${modelGroups.cloudModels.map((item) => html`<${ToolCard} key=${item.id} item=${foldedCard(item)} mode=${mode}
            composerOptions=${composerOptions} allowLaunch=${view.allowLaunch} consoleSupported=${view.consoleSupported}
            token=${token} setupStatus=${setupStatus} onRowUpdated=${handleRowUpdated} onActivationChanged=${handleActivationChanged}
            busyAny=${consoleBusy} onBusyChange=${setConsoleBusy} />`)}</ul></section>
      </details>
      <${Help} topic="apps.other_services" compact=${true} />
      ${view.executors.length > 0 && view.canStopAll && html`<${StopAll} token=${token} onChanged=${() => handleActivationChanged(null)} />`}`}
      ${mode !== "simple" && html`<${Tabs} id="apps-tabs" label=${t("ext.apps.tabs.label")} className="apps-tabs" selected=${tab} tabs=${tabs} onSelect=${setTab}
        after=${tab === "apps"
          ? html`<${Help} key=${tab === "apps" ? "executors" : "models"} topic="apps.executors" compact=${true} />`
          : html`<${Help} key=${tab === "apps" ? "executors" : "models"} topic="apps.models" compact=${true} />`}
        ...${tab === "apps" ? helpFor("apps.executors") : helpFor("apps.models")}>
        <section class="apps-section" aria-label=${selectedTab.label}>
          ${tab === "apps" && boxes}
          ${items.length > 0 ? html`<ul class="apps-grid">
            ${items.map((item) => html`<${ToolCard} key=${item.id} item=${foldedCard(item)}
              composerOptions=${composerOptions} onEffortChecked=${readOptions}
              allowLaunch=${view.allowLaunch} consoleSupported=${view.consoleSupported} token=${token} setupStatus=${setupStatus}
              onRowUpdated=${handleRowUpdated} onActivationChanged=${handleActivationChanged} onActivationsChanged=${reloadActivations}
              busyAny=${consoleBusy} onBusyChange=${setConsoleBusy} />`)}
          </ul>` : !(tab === "apps" && view.agents.length > 0) && html`<p class="muted">${t("ext.apps.empty_group")}</p>`}
          ${afterCards}
          ${tab === "apps" && html`<${AgentsSection} mode=${mode} token=${token} />`}
          ${tab === "apps" && html`<${RecipeSectionSlot} mode=${mode} token=${token} />`}
        </section>
      <//>
      ${draftModel}`}
    `}
  </section>`;
}

registerView({ id: "apps", label: () => t("ext.apps.view"), topic: "apps.view", component: AppsView, order: 70, owner: "apps", group: "primary", icon: "apps", mode: "simple" });
