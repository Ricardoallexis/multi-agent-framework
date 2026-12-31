// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Pure view data helpers for importing and exporting Offices; no DOM or network.
import { modeKey } from "../../js/gui-mode.js";
import { t } from "../../js/i18n.js";
import { coverageText, declarationName, displayName, joinNames } from "./model.js";

export { declarationName };

export const CHANGE_TEXT = Object.freeze({
  added: "ext.offices.change.added",
  changed: "ext.offices.change.changed",
  removed: "ext.offices.change.removed",
  unchanged: "ext.offices.change.unchanged",
});
export const FILE_CHANGE_TEXT = Object.freeze({
  added: "ext.offices.file_change.added",
  changed: "ext.offices.file_change.changed",
  removed: "ext.offices.file_change.removed",
});

export const TEAMS_NOTE = () => t("ext.offices.teams_note");
export const ZIP_UPLOAD_MAX_BYTES = 25 * 2 ** 20;
export const REMOVE_NOTICE = () => t("ext.offices.remove_notice");

const REASON_TEXT = Object.freeze({
  office_has_code: "ext.offices.error.office_has_code",
  office_stage_expired: "ext.offices.error.office_stage_expired",
  office_changed_since_card: "ext.offices.error.office_changed_since_card",
  zip_too_large: "ext.offices.error.zip_too_large",
  bundle_busy: "ext.offices.error.bundle_busy",
  office_area_exists: "ext.offices.error.office_area_exists",
  office_install_not_approved: "ext.offices.error.office_install_not_approved",
  office_source_unavailable: "ext.offices.error.office_source_unavailable",
  office_source_changed: "ext.offices.error.office_source_changed",
  office_source_unchanged: "ext.offices.error.office_source_unchanged",
  risk_ack_required: "ext.offices.error.risk_ack_required",
  advanced_mode_required: "ext.offices.error.advanced_mode_required",
  zip_invalid: "ext.offices.error.zip_invalid",
  zip_unsafe_entry: "ext.offices.error.zip_unsafe_entry",
});

const SCAN_KEYS = Object.freeze({
  safe: "ext.offices.scan.safe",
  caution: "ext.offices.scan.caution",
  do_not_install: "ext.offices.scan.do_not_install",
  not_analyzed: "ext.offices.scan.not_analyzed",
  unscanned: "ext.offices.scan.unscanned",
  pending: "ext.offices.scan.pending",
  running: "ext.offices.scan.running",
  off: "ext.offices.scan.off",
});

const arrayOfStrings = (value) => Array.isArray(value)
  ? value.filter((item) => typeof item === "string")
  : [];
const scanText = (value) => typeof value === "string" && Object.prototype.hasOwnProperty.call(SCAN_KEYS, value)
  ? t(SCAN_KEYS[value])
  : "";

function areaLevel(area) {
  if (area?.local_only || area?.data_class === "restricted") {
    return t("ext.offices.level.local_only");
  }
  if (area?.sensitivity === "sensitive" || area?.data_class === "sensitive") return t("ext.offices.level.sensitive");
  if (area?.sensitivity === "normal" || area?.sensitivity === "non_sensitive" || area?.data_class === "non_sensitive") {
    return t("ext.offices.level.normal");
  }
  return t("ext.offices.level.none");
}

function levelDescription(level) {
  return level === "code" ? t("ext.offices.level.has_code") : t("ext.offices.level.instructions_only");
}

// The server's fixed sentence about who wrote the office (OFFICE_NOTICE, services/offices.py) in the language and the words of
// the page; any other text is shown as it came.
const KNOWN_NOTICE = "Someone else wrote the instructions in this office. An active executor follows them within its working directory.";
export const originNotice = (notice) => (notice === KNOWN_NOTICE ? t("ext.offices.import.origin_notice") : notice);

const withDetail = (name, details) => (details.length
  ? t("ext.offices.import.with_detail", { name, detail: details.join(", ") }) : name);

// OFA-T10: the three lines the import card starts with: what it is, which areas it brings and which data it touches.
export function importSummary(view) {
  const list = (values) => (values.length ? joinNames(values) : t("ext.offices.import.summary.no_areas"));
  return [
    { key: "what", text: view.level },
    { key: "areas", text: list(view.areas.map((area) => withDetail(area.name, area.change ? [area.change] : []))) },
    { key: "data", text: list(view.areas.map((area) => withDetail(area.name, [area.level]))) },
  ].map((line) => ({ ...line, label: t("ext.offices.import.summary." + line.key) }));
}

// What the office will still need after the install, in plain words; how to solve each one is in the technical details.
export function importNeeds(view, { advanced = false } = {}) {
  const uncovered = view.areas.filter((area) => area.uncovered).map((area) => area.name);
  return [
    uncovered.length ? t("ext.offices.notice.named", { text: t("ext.offices.step.connect_app"), areas: joinNames(uncovered) }) : "",
    !view.fileToolsConfigured && view.areas.some((area) => area.workflowDeclarations.some((flow) => flow.fileTools.length))
      ? t(advanced ? "ext.offices.import.needs_folder" : "ext.offices.import.needs_folder_simple") : "",
  ].filter(Boolean);
}

const rows = (value, change) => (Array.isArray(value) ? value.map((item) => (item && typeof item === "object" ? change(item) : item)) : value);
const named = (value) => (typeof value === "string" ? declarationName(value) : value);

// The read of a package (/checks, /explain) with its areas, workflows, steps and inputs spelled out, for what is shown outside the
// technical details. An area takes its own name everywhere, so the model's words still find it.
export function plainReport(report) {
  if (!report || typeof report !== "object") return report;
  const names = new Map((Array.isArray(report.areas) ? report.areas : []).map((area) => [area?.id, displayName(area?.name, area?.id, "")]));
  const areaName = (id) => names.get(id) || named(id);
  const place = (row) => ({ ...row, area: areaName(row.area), workflow: named(row.workflow), step: named(row.step),
    ...(Array.isArray(row.inputs) ? { inputs: row.inputs.map(named) } : {}) });
  const inputs = (value) => rows(value, (item) => ({ ...item, from_input: named(item.from_input) }));
  const explanation = report.explanation && typeof report.explanation === "object"
    ? { ...report.explanation, areas: rows(report.explanation.areas, (row) => ({ ...row, area: areaName(row.area) })) } : report.explanation;
  return {
    ...report, explanation,
    areas: rows(report.areas, (area) => ({ ...area, id: areaName(area.id), name: areaName(area.id),
      workflows: rows(area.workflows, (flow) => ({ ...flow, id: named(flow.id) })) })),
    tools: rows(report.tools, (row) => ({ ...place(row), reads: inputs(row.reads), writes: inputs(row.writes) })),
    ...Object.fromEntries(["inputs", "inputs_unasked", "inputs_missing", "needs_file_tools_root"].map((key) => [key, rows(report[key], place)])),
  };
}

// The same for the answer of «Try in Mock».
export function plainTrial(trial) {
  if (!trial || typeof trial !== "object") return trial;
  return { ...trial, flows: rows(trial.flows, (flow) => ({ ...flow, area: named(flow.area), workflow: named(flow.workflow),
    steps: rows(flow.steps, (step) => ({ ...step, id: named(step.id) })),
    inputs: flow.inputs && typeof flow.inputs === "object"
      ? Object.fromEntries(Object.entries(flow.inputs).map(([key, value]) => [key, Array.isArray(value) ? value.map(named) : value]))
      : flow.inputs })) };
}

export function declaredFunctionsText(displayList, advanced) {
  const label = t(advanced ? "ext.offices.import.function_ids" : "ext.offices.import.declared_functions");
  return `${label}: ${displayList}`;
}

export function importTitle({ title, reimport, into }) {
  return title || (reimport ? t("ext.offices.reimport_title") : into
    ? t("ext.offices.add_area") : t("ext.offices.import.button"));
}

// OFA-T18: whether the package itself says it has nothing but instructions: no code of any kind, nothing the scanner found or still has
// to look at, and no risk to accept. What is missing or unknown counts as code, so the card keeps all its warnings.
const QUIET_SCANS = new Set(["off", "not_installed"]);
function isTextOnly(card) {
  const code = card?.code, scan = card?.scan;
  const none = (value) => Array.isArray(value) && value.length === 0;
  return card?.level === "data" && Boolean(code) && code.present === false && none(code.files) && none(code.functions) && none(code.python_contracts)
    && code.functions_unverified === false && code.python_contracts_unverified === false && card.risk_ack_required === false
    && Boolean(scan) && QUIET_SCANS.has(scan.state)
    && Object.values(scan.areas && typeof scan.areas === "object" ? scan.areas : {}).every((result) => QUIET_SCANS.has(result?.state));
}

// The short card of such a package: one sentence and the names of its areas. Only a draft is known to bring a coordinator: the card of an
// imported package does not say it. `touches` appears when an area works with data that is not normal, and `noLevel` names the areas
// that no app can work on until the person chooses their level.
export function plainCard(view, { draft = false } = {}) {
  const count = view.areas.length;
  const areas = count === 1 ? t("ext.offices.import.plain.one_area") : t("ext.offices.import.plain.areas", { count });
  const unset = view.areas.filter((area) => area.level === t("ext.offices.level.none"));
  const special = view.areas.filter((area) => area.level !== t("ext.offices.level.normal") && !unset.includes(area));
  return {
    text: draft ? t(modeKey("ext.offices.import.plain.with_coordinator"), { areas }) : t("ext.offices.import.plain.without_coordinator", { areas }),
    areas: view.areas.map((area) => area.name).join(" · "),
    touches: special.length ? t("ext.offices.import.summary.data") + ": " + joinNames(special.map((area) => withDetail(area.name, [area.level]))) : "",
    noLevel: unset.length ? t("ext.offices.import.plain.no_level", { areas: joinNames(unset.map((area) => area.name)) }) : "",
  };
}

export function cardView(card) {
  const areas = Array.isArray(card?.areas) ? card.areas : [];
  const scan = card?.scan && typeof card.scan === "object" ? card.scan : {};
  const sourceCode = card?.code && typeof card.code === "object" ? card.code : {};
  const officeName = card?.office?.name || t("ext.offices.office.default");
  const scanAreas = scan.areas && typeof scan.areas === "object" ? scan.areas : {};
  const fileChanges = Array.isArray(card?.file_changes) ? card.file_changes
    .filter((item) => item && typeof item === "object" && typeof item.path === "string"
      && !item.path.startsWith("/") && !item.path.includes("\\") && !item.path.split("/").includes("..")
      && Object.prototype.hasOwnProperty.call(FILE_CHANGE_TEXT, item.change))
    .map((item) => ({
      area: typeof item.area === "string" ? item.area : "",
      path: item.path,
      change: t(FILE_CHANGE_TEXT[item.change]),
    })) : [];
  const scanUnavailable = scan.state === "not_installed"
    || Object.values(scanAreas).some((result) => result?.state === "not_installed");
  const areaNames = new Map(areas.map((area) => [String(area?.id || ""), displayName(area?.name, area?.id, t("ext.offices.area.default"))]));
  return {
    title: String(officeName),
    notice: typeof card?.notice === "string" ? card.notice : "",
    level: levelDescription(card?.level),
    textOnly: isTextOnly(card),
    areas: areas.map((area) => {
      const declarations = area?.declares && typeof area.declares === "object" ? area.declares : {};
      const requirements = area?.requires && typeof area.requires === "object" ? area.requires : {};
      return {
        id: String(area?.id || ""),
        name: displayName(area?.name, area?.id, t("ext.offices.area.default")),
        level: areaLevel(area),
        members: (Array.isArray(area?.members) ? area.members : []).filter((member) => member && typeof member === "object")
          .map((member) => {
            const name = typeof member.name === "string" ? member.name : "";
            const identifiers = [member.id, member.agent].filter((value) => typeof value === "string");
            const fallback = member.kind === "agent" ? t("ext.offices.member.default_agent") : t("ext.offices.member.default");
            return {
              name: name && !identifiers.includes(name) ? name : fallback,
              role: typeof member.role === "string" ? member.role : "",
              kind: typeof member.kind === "string" ? member.kind : "",
            };
          }),
        requirement: typeof requirements.text === "string" ? requirements.text : t("ext.offices.requirement.default"),
        coverage: coverageText(requirements),
        uncovered: requirements.covered === false,
        declares: {
          workflows: arrayOfStrings(declarations.workflows),
          contracts: arrayOfStrings(declarations.contracts),
          roles: arrayOfStrings(declarations.roles),
        },
        workflowDeclarations: (Array.isArray(area?.workflow_declarations) ? area.workflow_declarations : [])
          .filter((item) => item && typeof item === "object")
          .map((item) => ({
            id: typeof item.id === "string" ? item.id : "",
            roles: arrayOfStrings(item.roles),
            fileTools: arrayOfStrings(item.file_tools),
          }))
          .filter((item) => item.id),
        change: CHANGE_TEXT[area?.change] ? t(CHANGE_TEXT[area.change]) : "",
      };
    }),
    fileChanges,
    fileToolsConfigured: card?.file_tools_configured === true,
    code: {
      present: sourceCode.present === true,
      files: arrayOfStrings(sourceCode.files),
      functions: arrayOfStrings(sourceCode.functions),
      functionsUnverified: sourceCode.functions_unverified === true,
      pythonContracts: arrayOfStrings(sourceCode.python_contracts),
      pythonContractsUnverified: sourceCode.python_contracts_unverified === true,
      scanUnavailable,
      verdict: scanUnavailable ? "" : scanText(typeof scan.verdict === "string" ? scan.verdict : scan.state),
      areas: Object.entries(scanAreas)
        .filter(([, result]) => result?.state !== "not_installed")
        .map(([id, result]) => ({
          id,
          name: areaNames.get(id) || t("ext.offices.area.default"),
          verdict: scanText(result?.verdict || result?.state) || t("ext.offices.scan.no_result"),
        })),
    },
    needsScanDecision: typeof scan.approval_id === "string" && scan.state === "pending",
    riskAckRequired: card?.risk_ack_required === true,
  };
}

export function errorText(reason, details = {}) {
  if (reason === "advanced_mode_required" && details?.action === "install_code") {
    return t(REASON_TEXT.office_has_code);
  }
  if (reason === "advanced_mode_required" && details?.action === "install_folder") {
    return t("ext.offices.error.install_folder_advanced");
  }
  if (REASON_TEXT[reason]) return t(REASON_TEXT[reason]);
  if (reason === "export_secret_found") {
    const findings = Array.isArray(details?.found) ? details.found : [];
    if (!findings.length) return t("ext.offices.error.export_secret");
    return findings.map((item) => {
      const path = typeof item?.path === "string" ? item.path : t("ext.offices.file.default");
      const line = Number.isInteger(item?.line) && item.line > 0 ? item.line : "?";
      return t("ext.offices.error.export_secret_at", { path, line });
    }).join(" ");
  }
  return t("ext.offices.error.default");
}

export function exportFileName(payload) {
  const supplied = typeof payload?.filename === "string" ? payload.filename : "";
  const name = supplied.replace(/\\/g, "/").split("/").pop()?.replace(/[\u0000-\u001f"]/g, "").trim();
  return name || t("ext.offices.export.filename");
}

export function exportDownloadedText(filename) {
  return t("ext.offices.export.downloaded", { filename });
}

export function includeCodeVisible(mode) {
  return mode === "advanced";
}

export function zipBody(filename, zipBase64, { into = null, reimport = null } = {}) {
  return {
    filename: String(filename || "").replace(/^.*[\\/]/, "").slice(0, 120),
    zip_base64: String(zipBase64 || ""),
    into: typeof into === "string" && into ? into : null,
    reimport: typeof reimport === "string" && reimport ? reimport : null,
  };
}

export function bytesToBase64(bytes) {
  let text = "";
  const view = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  for (let at = 0; at < view.length; at += 0x8000) text += String.fromCharCode(...view.subarray(at, at + 0x8000));
  return btoa(text);
}

export function exportWarningText(warning) {
  if (warning?.code === "export_model_not_portable") {
    return t("ext.offices.export.model_not_portable");
  }
  if (warning?.code === "export_personal_data_found") {
    return t("ext.offices.export.personal_data");
  }
  return t("ext.offices.export.warning");
}
