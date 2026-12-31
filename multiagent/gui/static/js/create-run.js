// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Create a run: workflow inputs as named fields (required ones marked and enforced), and a text
// preview of the prompt rendered by the server. The server rejects empty required inputs too.
// A declared input shows its label, a short description under it, the example as placeholder text,
// and a select for choices or a text area for long text; an undeclared one is derived from the
// prompt and shows the prompt line where it appears. Everything is plain text.
import { html, useState, useEffect, useRef } from "../vendor/htm-preact-standalone.module.js";
import { ApiError, apiGet, apiPost } from "./api.js";
import { Help, helpFor } from "./help.js";
import { fieldHelpEntry, modeHelpEntry } from "./help-text.js";
import {
  hasAvailableLocalModel, officeAreaAllowsCloud, officeAreaForBundle, officeAreaPrivacy, officeAreaRequiresLocal,
} from "./new-session-model.js";
import { errorText, exampleText, inputHelp, inputsNote, skipReason } from "./text.js";
import { t } from "./i18n.js";

const PREVIEW_DEBOUNCE_MS = 400;
const MODES = ["auto", "local", "cloud", "human_guided"];
export const OPERATING_MODES = [
  { value: "", label: "create_run.operating_mode_none" },
  { value: "supervised", label: "create_run.operating_mode_supervised" },
  { value: "autonomous", label: "create_run.operating_mode_autonomous" },
];

export function buildCreateRunBody({ workflowId, bundle, project, inputs, mode, sensitive, operatingMode }) {
  const body = {
    workflow_id: workflowId,
    bundle: bundle || null,
    project_name: project.trim(),
    inputs,
    execution_mode: mode,
    sensitive,
  };
  if (operatingMode) body.operating_mode = operatingMode;
  return body;
}

export function OperatingModeSelect({ value, disabled, onChange }) {
  return html`<div><label for="cr-operating-mode">${t("create_run.mode")} <span class="muted">(${t("create_run.optional")})</span></label>
    <${Help} topic="create.operating_mode" />
    <select id="cr-operating-mode" ...${helpFor("create.operating_mode")} value=${value} disabled=${disabled}
      onChange=${(event) => onChange(event.target.value)}>
      ${OPERATING_MODES.map((item) => html`<option key=${item.value} value=${item.value}>${t(item.label)}</option>`)}
    </select></div>`;
}

const newKey = () => (globalThis.crypto && crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random());
const asError = (failure) => (failure instanceof ApiError ? failure : new ApiError({ message: String(failure) }));

function FieldControl({ item, id, value, invalid, disabled, onChange, onBlur }) {
  const common = {
    id, disabled, "aria-required": item.required ? "true" : null, "aria-invalid": invalid ? "true" : null,
    onBlur: () => onBlur(item.name),
  };
  const change = (event) => onChange(item.name, event.target.value);
  if (item.type === "choice") {
    return html`<select ...${common} ...${helpFor("field." + item.name, { also: id + "-help" })} value=${value} onChange=${change}>
      <option value="">${item.required ? t("create_run.choose_option") : t("create_run.no_selection")}</option>
      ${(item.choices || []).map((choice) => html`<option key=${choice} value=${choice}>${choice}</option>`)}
    </select>`;
  }
  const placeholder = exampleText(item);
  // A declared "text" input is one line; long text and every derived input (its kind is unknown) use a text area.
  if (item.source === "declared" && item.type !== "long_text") {
    return html`<input type="text" ...${common} ...${helpFor("field." + item.name, { also: id + "-help" })} value=${value} placeholder=${placeholder} onInput=${change} />`;
  }
  const rows = item.type === "long_text" ? 5 : item.context ? 3 : 2;
  return html`<textarea ...${common} ...${helpFor("field." + item.name, { also: id + "-help" })} rows=${rows} value=${value} placeholder=${placeholder} onInput=${change}></textarea>`;
}

function Field({ item, value, touched, disabled, onChange, onBlur }) {
  const id = "input-" + item.name;
  const empty = !value.trim();
  const invalid = item.required && touched && empty;
  return html`<div class="field">
    <label for=${id}>${item.label} <code>${item.name}</code>
      ${item.required
        ? html`<span class="req"><span aria-hidden="true">*</span> ${t("create_run.required")}</span>`
        : html`<span class="muted">(${t("create_run.optional")})</span>`}</label>
    <${Help} topic=${"field." + item.name} entry=${fieldHelpEntry(item)} hint=${item.description || null} />
    <${FieldControl} item=${item} id=${id} value=${value} invalid=${invalid} disabled=${disabled}
      onChange=${onChange} onBlur=${onBlur} />
    <p id=${id + "-help"} class="help">${inputHelp(item)}</p>
    ${invalid && html`<p class="field-error" role="alert">${t("create_run.field_required_error")}</p>`}
  </div>`;
}

export function PreviewPanel({ preview, error, loading, headingLevel = 4 }) {
  const [copied, setCopied] = useState("");
  async function copy(step) {
    try { await navigator.clipboard.writeText(step.text); setCopied(t("create_run.prompt_copied", { id: step.id })); }
    catch (_) { setCopied(t("create_run.copy_blocked")); }
  }
  const firstRunnable = preview ? preview.steps.findIndex((step) => !step.skipped) : -1;
  return html`<section class="panel" aria-labelledby="preview-title">
    ${headingLevel === 3
      ? html`<h3 id="preview-title" class="ns-panel-title">${t("create_run.preview_title")}</h3>`
      : html`<h4 id="preview-title">${t("create_run.preview_title")}</h4>`}
    <${Help} topic="preview.panel" />
    ${error && html`<p class="message error" role="alert">${t("create_run.preview_failed", { error: errorText(error) })}</p>`}
    ${!preview && !error && html`<p class="muted">${loading ? t("create_run.generating_preview") : t("create_run.choose_workflow_preview")}</p>`}
    ${preview && html`<div aria-busy=${loading ? "true" : "false"}>
      ${preview.missing_inputs.length > 0 && html`<p class="notice">${t("create_run.missing_inputs", { names: preview.missing_inputs.join(", ") })}</p>`}
      ${preview.empty_optional_inputs.length > 0 && html`<p class="muted">${t("create_run.empty_optional_inputs", { names: preview.empty_optional_inputs.join(", ") })}</p>`}
      ${preview.steps.map((step, index) => step.skipped
        ? html`<p key=${step.id} class="skipped-step">${t("create_run.skipped_step", { id: step.id, reason: skipReason(step.skip) })}</p>`
        : step.function ? html`<p key=${step.id} class="muted">${t("create_run.function_step", { id: step.id, function: step.function, contract: step.contract })}</p>`
        : html`<details key=${step.id} open=${index === firstRunnable}>
            <summary>${t("create_run.step_summary", { id: step.id, prompt: step.prompt_id, version: step.prompt_version, contract: step.contract })}</summary>
            ${step.needs_previous_outputs && html`<p class="muted">${t("create_run.previous_outputs_note")}</p>`}
            <pre class="prompt">${step.text}</pre>
            <div class="actions"><button type="button" class="btn secondary small" ...${helpFor("preview.copy", { scope: step.id })}
              onClick=${() => copy(step)}>${t("create_run.copy_prompt")}</button>
              <${Help} topic="preview.copy" scope=${step.id} compact=${true} /></div>
          </details>`)}
      <p class="muted" role="status">${copied}</p>
    </div>`}
  </section>`;
}

// GUI4-T04: this existing form remains available from the new-session composer menu.
// initial may include { bundle, workflowId, project, values, mode, sensitive } plus officeId, privacy, connections and
// sensitiveTouched; the guided chat uses this context for «Ver como formulario». Without it the form opens empty.
export function CreateRun({ token, mock, onCreated, onClose, initial = null, headingLevel = 3 }) {
  const [bundles, setBundles] = useState([]);
  const [bundle, setBundle] = useState(initial ? initial.bundle || "" : "");
  const [workflows, setWorkflows] = useState([]);
  const [workflowId, setWorkflowId] = useState(initial ? initial.workflowId || "" : "");
  const [spec, setSpec] = useState(null);
  const [values, setValues] = useState({});
  const [touched, setTouched] = useState({});
  const [project, setProject] = useState(initial ? initial.project || "" : "");
  const [mode, setMode] = useState(initial && initial.mode ? initial.mode : "auto");
  const [operatingMode, setOperatingMode] = useState(initial && initial.operatingMode ? initial.operatingMode : "");
  const [sensitive, setSensitiveState] = useState(Boolean(initial && initial.sensitive));
  const [connections, setConnections] = useState(initial?.connections || null);
  const [connectionsLoading, setConnectionsLoading] = useState(!initial?.connections);
  const [connectionsError, setConnectionsError] = useState(null);
  const [officeList, setOfficeList] = useState({
    offices: Array.isArray(initial?.offices) ? initial.offices : (initial?.officeId ? [{ id: initial.officeId }] : []),
    loading: !Array.isArray(initial?.offices),
    error: null,
  });
  const [privacy, setPrivacy] = useState({
    officeId: initial?.officeId || "", data: initial?.privacy || null, loading: false, error: null,
  });
  const sensitiveTouched = useRef(Boolean(initial?.sensitiveTouched));
  const setSensitive = (value) => { sensitiveTouched.current = true; setSensitiveState(value); };
  const [confirmReal, setConfirmReal] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const [preview, setPreview] = useState(null);
  const [previewWorkflowKey, setPreviewWorkflowKey] = useState("");
  const [previewError, setPreviewError] = useState(null);
  const [previewing, setPreviewing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [submitError, setSubmitError] = useState(null);
  const ticket = useRef(0);
  const attempt = useRef({ fingerprint: "", key: "" });
  const sensitivityWorkflow = useRef([initial?.bundle || "", initial?.workflowId || ""].join("|"));
  // The first load keeps the workflow and the values of `initial`; after that, changing the origin or the workflow clears them.
  const seed = useRef(initial);

  useEffect(() => {
    apiGet("/gui/api/bundles", token).then((list) => setBundles(list)).catch((error) => setLoadError(asError(error)));
  }, [token]);

  useEffect(() => {
    if (connections) return undefined;
    let active = true;
    setConnectionsLoading(true);
    apiGet("/gui/api/connections", token).then(
      (data) => { if (active) { setConnections(data); setConnectionsLoading(false); setConnectionsError(null); } },
      (failure) => {
        if (active) { setConnectionsLoading(false); setConnectionsError(asError(failure)); }
      },
    );
    return () => { active = false; };
  }, [connections, token]);

  useEffect(() => {
    if (Array.isArray(initial?.offices)) {
      setOfficeList({ offices: initial.offices, loading: false, error: null });
      return undefined;
    }
    let active = true;
    setOfficeList((current) => ({ ...current, loading: true, error: null }));
    apiGet("/gui/api/offices", token).then(
      (result) => {
        if (active) setOfficeList({
          offices: Array.isArray(result?.offices) ? result.offices : [], loading: false, error: null,
        });
      },
      (failure) => {
        if (active) setOfficeList((current) => ({ ...current, loading: false, error: asError(failure) }));
      },
    );
    return () => { active = false; };
  }, [initial?.offices, token]);

  useEffect(() => {
    let current = true;
    if (!seed.current) setWorkflowId("");
    setSpec(null); setWorkflows([]); setLoadError(null);
    apiGet("/gui/api/workflows" + (bundle ? "?bundle=" + encodeURIComponent(bundle) : ""), token)
      .then((list) => { if (current) setWorkflows(list); })
      .catch((error) => { if (current) setLoadError(asError(error)); });
    return () => { current = false; };
  }, [bundle, token]);

  useEffect(() => {
    const area = officeAreaForBundle(bundle, officeList.offices);
    if (!bundle || !area) {
      setPrivacy({
        officeId: "", data: null, loading: Boolean(bundle && bundle.includes("__") && officeList.loading), error: null,
      });
      return undefined;
    }
    if (initial?.officeId === area.officeId && initial.privacy) {
      setPrivacy({ officeId: area.officeId, data: initial.privacy, loading: false, error: null });
      return undefined;
    }
    let active = true;
    setPrivacy({ officeId: area.officeId, data: null, loading: true, error: null });
    apiGet("/gui/api/offices/" + encodeURIComponent(area.officeId) + "/privacy", token).then(
      (data) => { if (active) setPrivacy({ officeId: area.officeId, data, loading: false, error: null }); },
      (failure) => {
        if (active) setPrivacy({ officeId: area.officeId, data: null, loading: false, error: asError(failure) });
      },
    );
    return () => { active = false; };
  }, [bundle, officeList, token, initial]);

  useEffect(() => {
    let current = true;
    const first = seed.current;
    seed.current = null;
    setSpec(null); setValues(first && first.values ? { ...first.values } : {}); setTouched({}); setPreview(null); setPreviewError(null);
    if (!workflowId) return undefined;
    apiGet("/gui/api/workflows/" + encodeURIComponent(workflowId) + "/inputs" + (bundle ? "?bundle=" + encodeURIComponent(bundle) : ""), token)
      .then((result) => { if (current) setSpec(result); })
      .catch((error) => { if (current) setLoadError(asError(error)); });
    return () => { current = false; };
  }, [workflowId]);

  const inputs = () => Object.fromEntries((spec ? spec.inputs : []).map((item) => [item.name, values[item.name] || ""]));

  const bundleOffice = officeAreaForBundle(bundle, officeList.offices);
  const privacyArea = bundleOffice && privacy.officeId === bundleOffice.officeId
    ? officeAreaPrivacy(privacy.data, bundleOffice.areaId) : null;
  const unresolvedOfficeBundle = Boolean(bundle && bundle.includes("__")
    && (officeList.error || (officeList.loading && !bundleOffice)));
  const privacyRequiresLocal = Boolean(bundleOffice && (
    privacy.officeId !== bundleOffice.officeId || privacy.loading || privacy.error
    || officeAreaRequiresLocal(privacy.data, bundleOffice.areaId)
  )) || unresolvedOfficeBundle;
  const sensitiveSelection = sensitive || privacyRequiresLocal;
  const privacyReason = privacyArea?.data_class === "sensitive"
    ? "privacy.sensitive_reason"
    : privacyArea?.data_class === "restricted"
      ? "privacy.local_only_reason"
      : privacyArea && !officeAreaAllowsCloud(privacy.data, bundleOffice.areaId)
        ? "privacy.office_reason" : "";
  const cloudPermission = bundleOffice
    ? officeAreaAllowsCloud(privacy.data, bundleOffice.areaId) && privacy.officeId === bundleOffice.officeId
    : !unresolvedOfficeBundle;
  const cloudAllowed = cloudPermission && !sensitiveSelection;
  const availableModes = MODES.filter((value) => cloudAllowed || value !== "cloud");
  const localModelKnown = Boolean(preview?.routing && previewWorkflowKey === [bundle || "", workflowId].join("|")
    && !previewing && !previewError
    && !connectionsLoading && !connectionsError && connections);
  const localModelAvailable = localModelKnown && hasAvailableLocalModel(connections, preview.routing);

  useEffect(() => {
    const key = [bundle, workflowId].join("|");
    if (sensitivityWorkflow.current !== key) {
      sensitivityWorkflow.current = key;
      sensitiveTouched.current = false;
      setSensitiveState(false);
    }
  }, [bundle, workflowId]);

  useEffect(() => {
    if (!workflowId || !spec) return;
    if (privacyRequiresLocal) setSensitiveState(true);
    else if (localModelKnown && !sensitiveTouched.current) setSensitiveState(localModelAvailable);
  }, [workflowId, spec, privacyRequiresLocal, localModelKnown, localModelAvailable]);

  useEffect(() => {
    if (mode === "cloud" && !cloudAllowed) setMode("auto");
  }, [mode, cloudAllowed]);

  useEffect(() => {
    if (!spec) return undefined;
    const mine = ++ticket.current;
    setPreviewWorkflowKey("");
    setPreviewing(true);
    const timer = setTimeout(async () => {
      try {
        const result = await apiPost("/gui/api/runs/preview", token, {
          workflow_id: workflowId, bundle: bundle || null, inputs: inputs(), execution_mode: mode, sensitive: sensitiveSelection,
        });
        if (mine !== ticket.current) return;
        setPreview(result); setPreviewWorkflowKey([bundle || "", workflowId].join("|"));
        setPreviewError(null); setPreviewing(false);
      } catch (error) {
        if (mine !== ticket.current) return;
        setPreviewError(asError(error)); setPreviewing(false);
      }
    }, PREVIEW_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [spec, values, mode, sensitiveSelection, token]);

  const missing = spec ? spec.inputs.filter((item) => item.required && !(values[item.name] || "").trim()) : [];
  const blockers = [];
  if (!workflowId) blockers.push(t("create_run.blocker_choose_workflow"));
  else if (!spec) blockers.push(t("create_run.blocker_wait_workflow"));
  if (project.trim().length < 2) blockers.push(t("create_run.blocker_project"));
  if (missing.length) blockers.push(t("create_run.blocker_required_inputs", { names: missing.map((item) => item.label + " (" + item.name + ")").join(", ") }));
  if (!mock && !confirmReal) blockers.push(t("create_run.blocker_confirm_real"));
  // UX-T39: «Ready» is never said beside an error or while something is still being read.
  const failed = Boolean(loadError || connectionsError || officeList.error || privacy.error || previewError || submitError);
  const checking = previewing || connectionsLoading || officeList.loading || privacy.loading;
  const readiness = blockers.length ? t("create_run.blockers_summary", { blockers: blockers.join(" ") })
    : failed ? "" : t(checking ? "create_run.checking" : "create_run.ready");

  function change(name, value) {
    setValues((previous) => ({ ...previous, [name]: value }));
    setSubmitError(null);
  }

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    if (blockers.length) {
      setTouched(Object.fromEntries((spec ? spec.inputs : []).map((item) => [item.name, true])));
      return;
    }
    const body = buildCreateRunBody({
      workflowId, bundle, project, inputs: inputs(), mode, sensitive: sensitiveSelection, operatingMode,
    });
    const fingerprint = JSON.stringify(body);
    if (attempt.current.fingerprint !== fingerprint) attempt.current = { fingerprint, key: newKey() };
    setBusy(true);
    setSubmitError(null);
    try {
      const run = await apiPost("/gui/api/runs", token, { ...body, idempotency_key: attempt.current.key });
      attempt.current = { fingerprint: "", key: "" };
      onCreated(run);
    } catch (failure) {
      const error = asError(failure);
      setSubmitError(error);
      const names = error.details && error.details.missing_inputs;
      if (names) setTouched((previous) => ({ ...previous, ...Object.fromEntries(names.map((name) => [name, true])) }));
    } finally {
      setBusy(false);
    }
  }

  const group = (title, items, help) => items.length === 0 ? null : html`<fieldset class="inputs">
    <legend>${title}</legend>
    ${help}
    ${items.map((item) => html`<${Field} key=${item.name} item=${item} value=${values[item.name] || ""}
      touched=${Boolean(touched[item.name])} disabled=${busy} onChange=${change}
      onBlur=${(name) => setTouched((previous) => ({ ...previous, [name]: true }))} />`)}
  </fieldset>`;
  const all = spec ? spec.inputs : [];
  const required = all.filter((item) => item.required);
  const optional = all.filter((item) => !item.required && !item.context);
  const context = all.filter((item) => item.context && !item.required);

  return html`<div class="create-run">
    <header class="row">
      ${headingLevel === 2 ? html`<h2>${t("create_run.title")}</h2>` : html`<h3>${t("create_run.title")}</h3>`}
      <div class="header-tools"><button type="button" class="btn secondary small" ...${helpFor("create.back")} onClick=${onClose}>${t("create_run.back")}</button>
        <${Help} topic="create.back" compact=${true} /></div>
    </header>
    ${loadError && html`<p class="message error" role="alert">${errorText(loadError)}</p>`}
    ${connectionsError && html`<p class="message error" role="alert">${errorText(connectionsError)}</p>`}
    ${officeList.error && html`<p class="message error" role="alert">${errorText(officeList.error)}</p>`}
    ${privacy.error && html`<p class="message error" role="alert">${errorText(privacy.error)}</p>`}
    ${privacy.loading && html`<p class="muted small" role="status">${t("new_session.loading_office_options")}</p>`}
    ${privacyReason && html`<p class="hint" role="status">${t(privacyReason)}</p>`}
    ${privacyRequiresLocal && localModelKnown && !localModelAvailable
      && html`<p class="hint" role="status">${t("privacy.no_local_model")}</p>`}
    <form class="stack" noValidate onSubmit=${submit} aria-busy=${busy ? "true" : "false"}>
      <div class="two">
        <div><label for="cr-bundle">${t("create_run.workflow_source")}</label>
          <${Help} topic="create.bundle" />
          <select id="cr-bundle" ...${helpFor("create.bundle")} value=${bundle} disabled=${busy} onChange=${(event) => setBundle(event.target.value)}>
            <option value="">${t("create_run.included_workflows")}</option>
            ${bundles.map((item) => html`<option key=${item.name} value=${item.name}>${t("create_run.bundle_option", { name: item.name })}</option>`)}
          </select></div>
        <div><label for="cr-workflow">${t("create_run.workflow")} <span class="req"><span aria-hidden="true">*</span> ${t("create_run.required")}</span></label>
          <${Help} topic="create.workflow" />
          <select id="cr-workflow" ...${helpFor("create.workflow")} value=${workflowId} disabled=${busy} aria-required="true"
            onChange=${(event) => setWorkflowId(event.target.value)}>
            <option value="">${t("create_run.choose_workflow")}</option>
            ${workflows.map((item) => html`<option key=${item.id} value=${item.id}>${item.id}</option>`)}
          </select></div>
      </div>
      ${spec && spec.description && html`<p class="workflow-description">${spec.description}</p>`}
      ${spec && html`<div class="muted">
        <p class="help">${t("create_run.steps")}</p>
        <${Help} topic="create.steps" />
        <ol class="step-list">${spec.steps.map((step) => html`<li key=${step.id}><strong>${step.id}</strong>${step.skipped_by_default ? " (" + t("create_run.skipped_by_default") + ")" : ""}${step.description ? ": " + step.description : ""}</li>`)}</ol>
        <p class="help">${inputsNote(spec)}</p></div>`}
      <div><label for="cr-project">${t("create_run.project")} <span class="req"><span aria-hidden="true">*</span> ${t("create_run.required")}</span></label>
        <${Help} topic="create.project" />
        <input id="cr-project" ...${helpFor("create.project")} maxlength="120" autocomplete="off" value=${project} disabled=${busy}
          aria-required="true" onInput=${(event) => setProject(event.target.value)} /></div>
      ${group(t("create_run.required_inputs"), required, html`<${Help} topic="create.inputs.required" />`)}
      ${group(t("create_run.optional_inputs"), optional, html`<${Help} topic="create.inputs.optional" />`)}
      ${context.length > 0 && html`<details><summary>${t("create_run.optional_context", { count: context.length })}</summary>${group(t("create_run.context"), context, html`<${Help} topic="create.inputs.context" />`)}</details>`}
      <div class="two">
        <div><label for="cr-mode">${t("create_run.execution_mode")}</label>
          <${Help} topic="create.mode" entry=${modeHelpEntry(mode)} />
          <select id="cr-mode" ...${helpFor("create.mode")} value=${mode} disabled=${busy} onChange=${(event) => setMode(event.target.value)}>
            ${availableModes.map((value) => html`<option key=${value} value=${value}>${t("create_run.execution_mode_" + value)}</option>`)}
          </select></div>
        <div class="check"><label><input type="checkbox" checked=${sensitiveSelection} disabled=${busy || privacyRequiresLocal} ...${helpFor("create.sensitive")}
          onChange=${(event) => setSensitive(event.target.checked)} /> ${t("privacy.local_only")}</label>
          <${Help} topic="create.sensitive" /></div>
      </div>
      <${OperatingModeSelect} value=${operatingMode} disabled=${busy} onChange=${setOperatingMode} />
      ${!mock && html`<div class="notice check"><label><input type="checkbox" checked=${confirmReal} disabled=${busy} ...${helpFor("create.confirm_real")}
        onChange=${(event) => setConfirmReal(event.target.checked)} /> ${t("create_run.confirm_real_text")}</label>
        <${Help} topic="create.confirm_real" /></div>`}
      ${submitError && html`<p class="message error" role="alert">${errorText(submitError)}</p>`}
      <p id="cr-blockers" class="hint" role="status">${readiness}</p>
      <div class="actions">
        <button type="submit" class="btn" disabled=${busy || blockers.length > 0} ...${helpFor("create.submit", { also: "cr-blockers" })}>${busy ? t("create_run.creating") : t("create_run.create")}</button>
        <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("create.cancel")} onClick=${onClose}>${t("create_run.cancel")}</button>
        <${Help} topic="create.cancel" compact=${true} />
      </div>
      <${Help} topic="create.submit" />
    </form>
    <${PreviewPanel} preview=${preview} error=${previewError} loading=${previewing} headingLevel=${headingLevel + 1} />
  </div>`;
}
