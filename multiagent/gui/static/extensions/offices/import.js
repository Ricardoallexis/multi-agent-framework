// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Import, export, reimport and remove actions for the Offices view (VOF-T02).
import { html, useCallback, useEffect, useRef, useState } from "../../vendor/htm-preact-standalone.module.js";
import { ApiError, apiGet, apiPost } from "../../js/api.js";
import { currentMode, onModeChange } from "../../js/gui-mode.js";
import { Help, helpFor } from "../../js/help.js";
import { t } from "../../js/i18n.js";
import {
  bytesToBase64,
  cardView,
  declarationName,
  declaredFunctionsText,
  errorText,
  exportFileName,
  exportWarningText,
  importNeeds,
  importSummary,
  importTitle,
  includeCodeVisible,
  originNotice,
  plainCard,
  ZIP_UPLOAD_MAX_BYTES,
  zipBody,
} from "./import-model.js";
import { ImportAssistant, forgetAssistant } from "./import-assistant.js";
import { failureView, rehearsalGate, rehearsalRequiredText, rehearseBody } from "./import-assistant-model.js";

const BASE = "/gui/api/offices";
// The card of a plain import survives a visit to #approvals, which unmounts this view (SEC-T04 pattern of the export assistant):
// the staged package id lives in module memory only, so a reload starts clean.
let rememberedStage = null;
export const hasRememberedStage = () => rememberedStage !== null;
const forgetStage = () => { if (rememberedStage) forgetAssistant(rememberedStage); rememberedStage = null; };
const stagePath = (stageId) => BASE + "/stage/" + encodeURIComponent(stageId);
const challengePath = (approvalId) => "/gui/api/approvals/" + encodeURIComponent(approvalId) + "/challenge";
const decisionPath = (approvalId) => "/gui/api/approvals/" + encodeURIComponent(approvalId) + "/decision";
const declarationList = (values, advanced) => values.map((value) => advanced ? value : declarationName(value)).join(", ");

function failureText(error) {
  const reason = error?.details?.reason || error?.details?.cause
    || (error?.status === 413 ? "zip_too_large" : error?.code);
  if (reason === "approval_session_unavailable" || reason === "missing_or_invalid_session") {
    return t("ext.offices.error.reopen_for_approval");
  }
  if (reason === "user_click_required") return t("ext.offices.error.reopen_for_decision");
  if (error?.message === t("ext.offices.error.invalid_approval_code")) return error.message;
  return errorText(reason, error?.details);
}

async function decideApproval(token, approvalId, { decision = "approve", fingerprint = "", riskAck = false } = {}) {
  const challenge = await apiPost(challengePath(approvalId), token, {});
  if (!challenge || typeof challenge.code !== "string" || !challenge.code) {
    throw new Error(t("ext.offices.error.invalid_approval_code"));
  }
  if (fingerprint && challenge.sha256 && challenge.sha256 !== fingerprint) {
    throw new ApiError({ code: "office_changed_since_card", details: { reason: "office_changed_since_card" } });
  }
  const body = { code: challenge.code, decision };
  if (riskAck === true) body.risk_ack = true;
  return apiPost(decisionPath(approvalId), token, body);
}

function bytesFromBase64(text) {
  const binary = atob(text);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

export async function exportOffice({ token, officeId, area = null, includeCode = false, post = apiPost }) {
  const path = BASE + "/" + encodeURIComponent(officeId) + "/export";
  const payload = await post(path, token, { area: area || null, include_code: includeCode === true });
  if (!payload || typeof payload.zip_base64 !== "string") {
    throw new Error(t("ext.offices.error.missing_export_file"));
  }
  if (typeof document === "undefined" || !document.body || typeof URL.createObjectURL !== "function") {
    throw new Error(t("ext.offices.error.cannot_download"));
  }
  const blob = new Blob([bytesFromBase64(payload.zip_base64)], { type: "application/zip" });
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = exportFileName(payload);
  link.hidden = true;
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    URL.revokeObjectURL(objectUrl);
  }
  return payload;
}

export function ImportOffice({
  token, into = null, reimport = null, onDone, initialCard = null, title = null, reviewChanges = false,
  onBack = null, titleRef = null,    // OFA-T11: a card made from a draft goes back to that draft, with the reason if there is one
}) {
  const [mode, setMode] = useState(currentMode);
  const [upload, setUpload] = useState(null);
  const [folder, setFolder] = useState("");
  const [card, setCard] = useState(initialCard);
  const [busy, setBusy] = useState(false);
  const [riskAck, setRiskAck] = useState(false);
  const [message, setMessage] = useState(null);
  const [error, setError] = useState("");
  const [trial, setTrial] = useState(null);       // the last answer of «Try in Mock» for this card (OFA-T06)
  const [trying, setTrying] = useState(false);    // OFA-T18: the trial of the short card, whose button is in its row
  const stageNow = useRef("");                    // an answer that arrives for another card is left out
  stageNow.current = card?.stage_id || "";
  const [forced, setForced] = useState(false);    // the install answered 409 rehearsal_required: the card's record is not enough
  const approvedForTrial = useRef("");            // the approval already decided before that 409, so a second install does not decide again
  const helpScope = reimport ? "reimport-" + reimport : into ? "area-" + into : "new-office";

  useEffect(() => onModeChange(setMode), []);
  const plainImport = !into && !reimport && !initialCard;
  useEffect(() => { if (plainImport && card?.stage_id) rememberedStage = card.stage_id; }, [card, plainImport]);
  useEffect(() => {
    // coming back from #approvals: ask again for the card of the package that was open
    if (!plainImport || card || !rememberedStage) return;
    const stageId = rememberedStage;
    apiGet(stagePath(stageId), token).then(setCard).catch((failure) => {
      if (failure?.status >= 400 && failure?.status < 500) { if (plainImport) forgetStage(); setError(failureText(failure)); }
    });
  }, []);

  // The card of a draft no longer works: the draft is still there and makes a new one.
  const goneToDraft = (failure) => {
    if (!onBack || !["office_stage_expired", "office_changed_since_card"].includes(failure?.details?.reason)) return false;
    onBack(t("ext.offices.create.error.stage_gone"));
    return true;
  };

  const refreshCard = useCallback(async (stageId) => {
    try {
      const updated = await apiGet(stagePath(stageId), token);
      setCard(updated);
      setError("");
      return updated;
    } catch (failure) {
      const reason = failure?.details?.reason;
      if (goneToDraft(failure)) return null;
      setError(failureText(failure));
      if (plainImport && failure?.status >= 400 && failure?.status < 500) forgetStage();
      if (reason === "office_stage_expired" || reason === "office_changed_since_card"
          || reason === "office_source_changed" || reason === "office_source_unavailable") setCard(null);
      return null;
    }
  }, [token]);

  const chooseZip = async (event) => {
    const file = event.target.files && event.target.files[0];
    event.target.value = "";
    setError("");
    setMessage(null);
    setUpload(null);
    if (!file) return;
    if (file.size > ZIP_UPLOAD_MAX_BYTES) {
      setError(errorText("zip_too_large"));
      return;
    }
    try {
      setUpload({ filename: file.name, zipBase64: bytesToBase64(new Uint8Array(await file.arrayBuffer())) });
    } catch (_) {
      setError(t("ext.offices.error.read_file"));
    }
  };

  const prepareZip = async () => {
    if (!upload || busy) return;
    setBusy(true);
    setError("");
    setMessage(null);
    try {
      const body = zipBody(upload.filename, upload.zipBase64, { into, reimport });
      setCard(await apiPost(BASE + "/stage-zip", token, body));
      setRiskAck(false);
      setTrial(null);
      setForced(false);
    } catch (failure) {
      if (failure?.details?.reason === "office_source_changed"
          || failure?.details?.reason === "office_source_unavailable") setCard(null);
      setError(failureText(failure));
    } finally {
      setBusy(false);
    }
  };

  const prepareFolder = async () => {
    if (!folder.trim() || busy) return;
    setBusy(true);
    setError("");
    setMessage(null);
    try {
      const staged = await apiPost(BASE + "/stage-folder", token, {
        folder: folder.trim(), into: into || null, reimport: reimport || null,
      });
      setCard(staged);
      setRiskAck(false);
      setTrial(null);
      setForced(false);
    } catch (failure) {
      setError(failureText(failure));
    } finally {
      setBusy(false);
    }
  };

  const scanDecision = async (decision) => {
    if (!card?.scan?.approval_id || busy) return;
    setBusy(true);
    setError("");
    try {
      await decideApproval(token, card.scan.approval_id, { decision });
      if (decision === "reject") {
        await apiPost(stagePath(card.stage_id) + "/discard", token, {});
        if (plainImport) forgetStage();
        if (onBack) { onBack(t("ext.offices.scan.denied")); return; }
        setCard(null);
        setUpload(null);
        setMessage(t("ext.offices.scan.denied"));
      } else {
        setMessage(t("ext.offices.scan.allowed"));
        await refreshCard(card.stage_id);
      }
    } catch (failure) {
      setError(failureText(failure));
    } finally {
      setBusy(false);
    }
  };

  const install = async () => {
    if (!card || busy || (card.risk_ack_required && !riskAck)) return;
    if (gate && gate.blocksInstall) {
      setError(gate.text);
      return;
    }
    setBusy(true);
    setError("");
    setMessage(null);
    try {
      if (approvedForTrial.current !== card.approval_id) {
        await decideApproval(token, card.approval_id, {
          fingerprint: card.fingerprint,
          riskAck: card.risk_ack_required === true && riskAck === true,
        });
      }
      const installed = await apiPost(stagePath(card.stage_id) + "/install", token, { approval_id: card.approval_id });
      if (plainImport) forgetStage();
      onDone(installed);
    } catch (failure) {
      const needsTrial = rehearsalRequiredText(failure);
      if (needsTrial) {
        approvedForTrial.current = card.approval_id;
        setTrial(null);
        setForced(true);
        setError(needsTrial);
      } else if (!goneToDraft(failure)) {
        setError(failureText(failure));
      }
    } finally {
      setBusy(false);
    }
  };

  // The same trial that import-assistant.js offers; that component draws its state and its result under the row.
  const tryIt = async () => {
    if (!card || busy || trying) return;
    const stage = card.stage_id;
    setTrying(true);
    setError("");
    try {
      const result = await apiPost(stagePath(stage) + "/rehearse", token, rehearseBody());
      if (stageNow.current !== stage) return;
      setTrial(result);
      setForced(false);
    } catch (failure) {
      if (stageNow.current !== stage) return;
      if (goneToDraft(failure)) return;
      const failed = failureView(failure, { advanced: mode === "advanced" });
      if (failed.stale) setTrial(null);
      setError(failed.text);
    } finally {
      setTrying(false);
    }
  };

  const cancel = async () => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      if (card?.stage_id) await apiPost(stagePath(card.stage_id) + "/discard", token, {});
      if (plainImport) forgetStage();
      if (onBack) onBack();
      else onDone();
    } catch (failure) {
      if (goneToDraft(failure)) return;
      setError(failureText(failure));
    } finally {
      setBusy(false);
    }
  };

  const read = card ? cardView(card) : null;
  const origin = read && originNotice(read.notice);
  const view = read && { ...read, notice: onBack && origin === t("ext.offices.import.origin_notice") ? t("ext.offices.create.origin") : origin };
  const gate = card ? rehearsalGate(card.import_checks, trial, { forced }) : null;
  const scanRunning = card?.scan?.state === "running";
  const advanced = mode === "advanced";
  const showIncludeCode = includeCodeVisible(mode);
  // OFA-T18: a new package that is only instructions gets a short card. An import over something installed keeps the full one: it has
  // changes to review.
  const plain = view && view.textOnly && !reimport && !into && !reviewChanges ? plainCard(view, { draft: Boolean(onBack) }) : null;
  const backButton = (look) => (onBack ? html`<button type="button" class=${"btn secondary" + look} disabled=${busy} ...${helpFor("offices.create_use", { scope: "card" })} onClick=${cancel}>${t("ext.offices.create.back")}</button>
      <${Help} topic="offices.create_use" compact=${true} scope="card" />`
    : html`<button type="button" class=${"btn secondary" + look} disabled=${busy} ...${helpFor("offices.import_office", { scope: helpScope })} onClick=${cancel}>${t("ext.offices.cancel")}</button>
      <${Help} topic="offices.import_office" compact=${true} scope=${helpScope} />`);
  const installButton = view && html`<button type="button" class=${"btn" + (view.needsScanDecision ? " secondary" : "")} disabled=${busy || scanRunning || view.needsScanDecision || (view.riskAckRequired && !riskAck)}
    ...${helpFor("offices.install", { scope: helpScope + "-install" })}
    onClick=${install}>${busy ? t("ext.offices.import.installing") : reimport
      ? t("ext.offices.update.button") : t("ext.offices.install.button")}</button>`;
  const warnings = card && Array.isArray(card.warnings) && card.warnings.length > 0 && html`<ul class="offices-import-warnings">
    ${card.warnings.map((warning, index) => html`<li key=${index}>${exportWarningText(warning)}</li>`)}
  </ul>`;
  return html`<section class="offices-importer" aria-label=${onBack ? title : t("ext.offices.import.title")}>
    <div class="offices-import-head">
      <p class="offices-import-title" ref=${titleRef} tabIndex=${titleRef ? "-1" : undefined}><strong>${importTitle({ title, reimport, into })}</strong></p>
      ${!plain && backButton("")}
    </div>
    ${!card && html`<div class="offices-import-form">
      <label class="offices-import-field">${t("ext.offices.import.zip_file")}
        <input type="file" accept=".zip,application/zip" disabled=${busy}
          ...${helpFor("offices.import_office", { scope: helpScope })} onChange=${chooseZip} />
      </label>
      ${upload && html`<p class="offices-import-file">${upload.filename}</p>
        <button type="button" class="btn" disabled=${busy} ...${helpFor("offices.import_office", { scope: helpScope })} onClick=${prepareZip}>
          ${busy ? t("ext.offices.import.preparing") : t("ext.offices.import.review")}
        </button>`}
      ${showIncludeCode && html`<label class="offices-import-field">${t("ext.offices.import.folder_path")}
        <input type="text" value=${folder} placeholder=${t("ext.offices.import.folder_placeholder")} disabled=${busy}
          ...${helpFor("offices.import_office", { scope: helpScope + "-folder" })} onInput=${(event) => setFolder(event.target.value)} />
      </label>
      <p class="muted small">${t("ext.offices.import.folder_note")}</p>
      <button type="button" class="btn secondary" disabled=${busy || !folder.trim()}
        ...${helpFor("offices.import_office", { scope: helpScope + "-folder" })} onClick=${prepareFolder}>${t("ext.offices.import.review_folder")}</button>
      <${Help} topic="offices.import_office" compact=${true} scope=${helpScope + "-folder"} />`}
    </div>`}
    ${error && html`<p class="message error small" role="alert">${error}</p>`}
    ${message && html`<p class="message small" role="status">${message}</p>`}
    ${view && html`<article class=${"offices-import-card" + (plain ? " is-plain" : "")} aria-label=${view.title}>
      <p class="offices-import-title"><strong>${view.title}</strong></p>
      ${plain ? html`<p>${plain.text}</p>
      <p class="offices-import-names">${plain.areas}</p>
      ${plain.touches && html`<p class="offices-import-meta">${plain.touches}</p>`}
      ${plain.noLevel && html`<p class="offices-import-meta">${plain.noLevel}</p>`}` : html`<ul class="offices-import-summary">${importSummary(view).map((line) => html`<li key=${line.key}><strong>${line.label}:</strong> ${line.text}</li>`)}</ul>
      `}
      <p class="offices-import-notice">${view.notice}</p>
      ${reviewChanges && html`<p><strong>${t("ext.offices.import.review_changes")}</strong></p>`}
      <p class="offices-import-teams">${t("ext.offices.teams_note")}</p>
      ${advanced
        ? html`<${Help} topic="offices.card" compact=${true} scope=${helpScope} />`
        : html`<${Help} topic="offices.import_card_simple" compact=${true} scope=${helpScope} />`}
      ${importNeeds(view, { advanced }).map((need) => html`<p key=${need} class="offices-import-meta">${need}</p>`)}
      ${plain && html`<div class="offices-import-row-main">
        <div class="offices-import-choice">${installButton}<${Help} topic="offices.install" compact=${true} scope=${helpScope + "-install"} /></div>
        <div class="offices-import-choice">
          <button type="button" class="btn secondary" disabled=${busy || trying} ...${helpFor("offices.rehearse", { scope: helpScope + "-row" })}
            onClick=${tryIt}>${trying ? t("ext.offices.ia.rehearse_running") : t("ext.offices.ia.rehearse")}</button>
          <${Help} topic="offices.rehearse" compact=${true} scope=${helpScope + "-row"} />
        </div>
        <div class="offices-import-choice is-last">${backButton(" offices-import-back")}</div>
      </div>
      ${trying && html`<p class="muted small" role="status">${t("ext.offices.ia.rehearse_running")}</p>`}`}
      ${!plain && html`<div class="offices-import-code">
        <p>${view.code.present ? t("ext.offices.import.code_present") : t("ext.offices.import.code_absent")}</p>
        ${view.code.functionsUnverified && html`<p>${advanced ? t("ext.offices.import.functions_unverified") : t("ext.offices.import.functions_unverified_simple")}</p>`}
        ${view.code.pythonContractsUnverified && html`<p>${advanced ? t("ext.offices.import.contracts_not_run") : t("ext.offices.import.contracts_not_run_simple")}</p>`}
        ${view.code.scanUnavailable && !view.textOnly && html`<p role="status">${t("ext.offices.import.scanner_unavailable")}</p>`}
        ${view.code.verdict && html`<p>${t("ext.offices.import.scan_result")}: ${view.code.verdict}</p>`}
        ${view.code.areas.map((item) => html`<p key=${item.id}>${item.name}: ${item.verdict}</p>`)}
      </div>`}
      <details class="offices-import-technical" open=${reviewChanges}>
        <summary>${t("ext.offices.import.technical")}</summary>
        ${view.fileChanges.length > 0 && html`<section class="offices-import-files" aria-label=${t("ext.offices.import.file_changes")}>
          <p><strong>${t("ext.offices.import.file_changes")}</strong></p>
          <ul>${view.fileChanges.map((file, index) => html`<li key=${file.area + "|" + file.path + "|" + index}>
            ${file.area && html`<strong>${file.area}: </strong>`}${file.path} — ${file.change}
          </li>`)}</ul>
        </section>`}
        <ul class="offices-import-areas">
          ${view.areas.map((area) => html`<li key=${area.id} class="offices-import-area">
            <div class="offices-import-row"><strong>${area.name}</strong>${area.change && html`<span>${area.change}</span>`}</div>
            ${advanced && html`<p><code>${area.id}</code></p>`}
            <p>${t("ext.offices.import.members")}: ${area.members.length
              ? area.members.map((member) => [member.name, member.role].filter(Boolean).join(" · ")).join(", ")
              : t("ext.offices.import.no_members")}</p>
            ${(advanced ? area.requirement : area.coverage) && html`<p>${advanced ? area.requirement : area.coverage}</p>`}
            <p>${t("ext.offices.level.label")}: ${area.level}</p>
            <p>${advanced ? t("ext.offices.import.workflows") : t("ext.offices.import.workflows_simple")}: ${declarationList(area.declares.workflows, advanced) || t("ext.offices.import.none_declared")}</p>
            <p>${advanced ? t("ext.offices.import.contracts") : t("ext.offices.import.contracts_simple")}: ${declarationList(area.declares.contracts, advanced) || t("ext.offices.import.none_declared")}</p>
            <p>${t("ext.offices.import.team_roles")}: ${declarationList(area.declares.roles, advanced) || t("ext.offices.import.none_declared")}</p>
            ${area.workflowDeclarations.map((workflow) => html`<div key=${workflow.id}>
              ${workflow.roles.length
                ? html`<p>${advanced ? t("ext.offices.import.workflow_requires_roles", {
                  workflow: declarationList([workflow.id], advanced), roles: declarationList(workflow.roles, advanced),
                }) : t("ext.offices.import.workflow_requires_roles_simple", {
                  workflow: declarationList([workflow.id], advanced), roles: declarationList(workflow.roles, advanced),
                })}</p>`
                : html`<p>${advanced
                  ? t("ext.offices.import.workflow_no_roles", { workflow: declarationList([workflow.id], advanced) })
                  : t("ext.offices.import.workflow_no_roles_simple", { workflow: declarationList([workflow.id], advanced) })}</p>`}
              ${workflow.fileTools.length > 0 && html`<p>${view.fileToolsConfigured
                ? (advanced ? t("ext.offices.import.workflow_uses_file_tools") : t("ext.offices.import.workflow_uses_file_tools_simple"))
                : (advanced ? t("ext.offices.import.workflow_needs_file_tools") : t("ext.offices.import.workflow_needs_file_tools_simple"))}</p>
                ${advanced && html`<p>${t("ext.offices.import.required_tools")}: ${workflow.fileTools.join(", ")}</p>`}`}
            </div>`)}
          </li>`)}
        </ul>
        ${advanced && view.code.files.length > 0 && html`<p>${t("ext.offices.import.code_files")}: ${view.code.files.join(", ")}</p>`}
        ${view.code.functions.length > 0 && html`<p>${declaredFunctionsText(declarationList(view.code.functions, advanced), advanced)}</p>`}
        ${advanced && view.code.pythonContracts.length > 0 && html`<p>${t("ext.offices.import.python_contracts_unverified")}: ${view.code.pythonContracts.join(", ")}</p>`}
      </details>
      <${ImportAssistant} key=${card.stage_id} token=${token} stageId=${card.stage_id} checks=${card.import_checks} trial=${trial}
        forced=${forced} onTrial=${(result) => { setTrial(result); setForced(false); }} disabled=${busy} scope=${helpScope} tryButton=${!plain} />
      ${view.needsScanDecision && html`<div class="offices-import-actions" role="group" aria-label=${t("ext.offices.import.allow_scan")}>
        <button type="button" class="btn" disabled=${busy} ...${helpFor("offices.install", { scope: helpScope + "-scan" })}
          onClick=${() => scanDecision("approve")}>${t("ext.offices.import.allow_scan")}</button>
        <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("offices.install", { scope: helpScope + "-scan" })}
          onClick=${() => scanDecision("reject")}>${t("ext.offices.privacy.deny")}</button>
        <${Help} topic="offices.install" compact=${true} scope=${helpScope + "-scan"} />
      </div>`}
      ${view.riskAckRequired && html`<label class="check-inline offices-risk-ack">
        <input type="checkbox" checked=${riskAck} disabled=${busy} ...${helpFor("offices.install", { scope: helpScope + "-risk" })}
          onChange=${(event) => setRiskAck(event.target.checked)} />
        ${t("ext.offices.import.risk_ack")}
      </label>
      <${Help} topic="offices.install" compact=${true} scope=${helpScope + "-risk"} />`}
      ${!plain && html`<div class="offices-import-actions">
        ${installButton}
        ${scanRunning && (advanced ? html`<button type="button" class="btn secondary" disabled=${busy}
            ...${helpFor("offices.card", { scope: helpScope + "-refresh" })} onClick=${() => refreshCard(card.stage_id)}>${t("ext.offices.import.refresh_card")}</button>
            <${Help} topic="offices.card" compact=${true} scope=${helpScope + "-refresh"} />`
          : html`<button type="button" class="btn secondary" disabled=${busy}
            ...${helpFor("offices.import_card_simple", { scope: helpScope + "-refresh" })} onClick=${() => refreshCard(card.stage_id)}>${t("ext.offices.import.refresh_card")}</button>
            <${Help} topic="offices.import_card_simple" compact=${true} scope=${helpScope + "-refresh"} />`)}
        <${Help} topic="offices.install" compact=${true} scope=${helpScope + "-install"} />
      </div>`}
      ${warnings}
    </article>`}
  </section>`;
}

export function OfficeSourceUpdate({ token, officeId, onDone }) {
  const [card, setCard] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const path = BASE + "/" + encodeURIComponent(officeId);

  async function prepareUpdate() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      setCard(await apiPost(path + "/stage-source-update", token, {}));
    } catch (failure) {
      setError(failureText(failure));
    } finally {
      setBusy(false);
    }
  }

  async function finishUpdate() {
    setCard(null);
    try {
      onDone(await apiGet(path, token));
    } catch (failure) {
      setError(failureText(failure));
    }
  }

  return html`<div class="offices-source-update">
    ${!card && html`<button type="button" class="btn secondary small" disabled=${busy}
      ...${helpFor("offices.import_office", { scope: "source-update-" + officeId })}
      onClick=${prepareUpdate}>${t("ext.offices.update.button")}</button>
      <${Help} topic="offices.import_office" compact=${true} scope=${"source-update-" + officeId} />`}
    ${error && html`<p class="message error small" role="alert">${error}</p>`}
    ${card && html`<${ImportOffice} token=${token} reimport=${officeId} initialCard=${card}
      title=${t("ext.offices.update.button")} reviewChanges=${true} onDone=${finishUpdate} />`}
  </div>`;
}
