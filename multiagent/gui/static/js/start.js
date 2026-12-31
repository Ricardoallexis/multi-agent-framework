// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// «Inicio» (INI-T03, route #start, simple mode): only the steps that are still missing, each with its action, and «Tiempos». The
// server decides what is done (GET /gui/api/start); this view draws it, asks again every POLL_MS while it is open and never leaves
// a request pending behind another (the first answer of a process can take several seconds). Every text is plain text.
// The sidebar reads the same answer through useStartStatus, so both share one request at a time.
import { html, useCallback, useEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { apiGet, apiPost } from "./api.js";
import { currentMode } from "./gui-mode.js";
import { Help, helpFor } from "./help.js";
import { t } from "./i18n.js";
import { CHECKING_TEXT, EXAMPLE_OFFICE_ID, EXAMPLE_PATH, OFFICES_PATH, POLL_MS, START_PATH, backToMockAction,
  copyTimes, displayTimesText, firstSteps, inStartSidebar, startRows } from "./start-model.js";

// ---- one shared answer, one request at a time --------------------------------------------------------------------------------
let snapshot = { status: null, failed: false };
let inflight = null;
const listeners = new Set();

// Asks for the status unless a request is already running (then it returns that one).
export function refreshStart(token) {
  if (inflight) return inflight;
  inflight = apiGet(START_PATH, token)
    .then((status) => { snapshot = { status, failed: false }; })
    .catch(() => { snapshot = { status: snapshot.status, failed: true }; })
    .finally(() => { inflight = null; for (const listener of [...listeners]) listener(snapshot); });
  return inflight;
}

// The latest answer ({ status, failed }); `status` is null until the first one arrives.
export function useStartStatus(token) {
  const [value, setValue] = useState(snapshot);
  useEffect(() => {
    listeners.add(setValue);
    setValue(snapshot);
    return () => { listeners.delete(setValue); };
  }, []);
  useEffect(() => { refreshStart(token); }, [token]);
  return value;
}

const errorText = (error) => (error && error.message) || t("start.action_error");

// UX-T06: the «First steps» card of the welcome screen (simple mode). Up to three of the steps that are still missing, each with
// its first action, from the same model as «Inicio» (firstSteps → startRows → actionsFor). A link only navigates; a POST asks the
// same confirmation as in «Inicio» before it runs, and nothing runs by itself. With no step left, or in advanced mode, it draws nothing.
// UX-T38: while nobody can work with the person, or every app is paused, the model gives one step with its own title and note. The
// chats, the documents and the rest of the program stay as they are.
export function FirstStepsCard({ token }) {
  const { status } = useStartStatus(token);
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(null);
  const [message, setMessage] = useState(null);
  const steps = currentMode() === "simple" ? firstSteps(status) : [];
  if (!steps.length) return null;
  const heading = steps[0].heading || t("start.card_title");
  const run = async (action) => {
    setBusy(true);
    setMessage(null);
    try {
      const answer = await apiPost(action.path, token, action.body || {});
      setMessage({ kind: "ok", text: answer?.restart_required ? t("start.restart_required") : (answer && answer.text) || t("start.done") });
      setAsking(null);
      await refreshStart(token);
    } catch (error) {
      setMessage({ kind: "error", text: errorText(error) });
    } finally {
      setBusy(false);
    }
  };
  // The one «?» of the card's head (scope "card") describes every control of the card.
  return html`<section class="first-steps" aria-label=${heading}>
    <div class="first-steps-head">
      <h2 class="first-steps-title">${heading}</h2>
      <${Help} topic="start.steps" scope="card" compact=${true} />
    </div>
    <ul class="first-steps-list">
      ${steps.map((step) => html`<li key=${step.id} class="first-step">
        <span class="first-step-title">${step.title}</span>
        ${step.action && (step.action.kind === "link"
          ? html`<a class="btn secondary first-step-action" href=${step.action.href} ...${helpFor("start.steps", { scope: "card" })}>${step.action.label}</a>`
          : html`<button type="button" class="btn secondary first-step-action" disabled=${busy} ...${helpFor("start.steps", { scope: "card" })}
              onClick=${() => (step.action.confirm ? setAsking(step.action) : run(step.action))}>${step.action.label}</button>`)}
        ${asking && step.action && asking.label === step.action.label && html`<div class="start-confirm first-step-confirm" role="alert">
          <p class="small">${asking.note}</p>
          <button type="button" class="btn" disabled=${busy} ...${helpFor("start.steps", { scope: "card" })} onClick=${() => run(asking)}>${t("start.real_models")}</button>
          <button type="button" class="btn secondary" ...${helpFor("start.steps", { scope: "card" })} onClick=${() => setAsking(null)}>${t("start.cancel")}</button>
        </div>`}
      </li>`)}
    </ul>
    ${steps[0].note && html`<span class="first-steps-note muted small">${steps[0].note}</span>`}
    ${message && html`<p class=${"message small" + (message.kind === "error" ? " error" : "")} role=${message.kind === "error" ? "alert" : "status"}>${message.text}</p>`}
    ${inStartSidebar(status) && html`<a class="first-steps-all" href="#start" ...${helpFor("start.steps", { scope: "card" })}>${t("start.card_all")}</a>`}
  </section>`;
}

export function Start({ token }) {
  const { status, failed } = useStartStatus(token);
  const [officeStatus, setOfficeStatus] = useState({ example_available: false, example_installed: false });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(null);    // { kind: "ok" | "error", text }
  const [asking, setAsking] = useState(null);      // the action whose confirmation is open
  const [switched, setSwitched] = useState(null);  // "real" once the setting was changed and the person has not restarted yet
  const [copied, setCopied] = useState("");
  const offices = useRef(null);

  // The office listing says whether the example can be installed and whether its menu area can be tried.
  const loadOffices = useCallback(() => {
    if (offices.current) return offices.current;
    offices.current = apiGet(OFFICES_PATH, token)
      .then((answer) => {
        const installed = Array.isArray(answer && answer.offices) ? answer.offices : [];
        setOfficeStatus({
          example_available: Boolean(answer && answer.example_available),
          example_installed: installed.some((office) => office && office.id === EXAMPLE_OFFICE_ID),
        });
      })
      .catch(() => setOfficeStatus({ example_available: false, example_installed: false }))
      .finally(() => { offices.current = null; });
    return offices.current;
  }, [token]);
  const refresh = useCallback(() => { refreshStart(token); loadOffices(); }, [token, loadOffices]);
  useEffect(() => {
    loadOffices();
    const timer = setInterval(refresh, POLL_MS);
    return () => clearInterval(timer);
  }, [refresh, loadOffices]);

  const run = async (action) => {
    setBusy(true);
    setMessage(null);
    try {
      const answer = await apiPost(action.path, token, action.body || {});
      if (action.path.endsWith("/settings/models")) setSwitched(answer && answer.models === "real" ? "real" : null);
      setMessage({ kind: "ok", text: answer?.restart_required ? t("start.restart_required") : (answer && answer.text) || t("start.done") });
      setAsking(null);
      if (action.path === EXAMPLE_PATH) await loadOffices();
      await refreshStart(token);
    } catch (error) {
      setMessage({ kind: "error", text: errorText(error) });
    } finally {
      setBusy(false);
    }
  };
  const press = (action) => (action.confirm ? setAsking(action) : run(action));
  const copy = async () => {
    try {
      setCopied((await copyTimes(status, (text) => navigator.clipboard.writeText(text))) ? t("start.copied") : "");
    } catch (_) {
      setCopied(t("start.copy_error"));
    }
  };

  const rows = startRows(status ? { ...status, ...officeStatus } : null);
  const back = backToMockAction(status) || (switched === "real" ? backToMockAction({ models: "real" }) : null);
  const text = displayTimesText(status);
  return html`<div class="start">
    <${Help} topic="start.steps" />
    ${!status && !failed && html`<p class="muted small" role="status" aria-busy="true">${CHECKING_TEXT}</p>`}
    ${!status && failed && html`<p class="message error small" role="alert">${t("start.read_error")}</p>`}
    ${status && failed && html`<p class="message error small" role="alert">${t("start.update_error")}</p>`}
    ${status && rows.length === 0 && html`<p class="muted" role="status">${t("start.no_steps")}</p>`}
    <ol class="start-steps">
      ${rows.map((row) => html`<li key=${row.id} class="start-step">
        <span class="start-step-title">${row.title}</span>
        ${row.note && html`<span class="muted small">${row.note}</span>`}
        <div class="start-actions">
          ${row.actions.map((action) => (action.kind === "link"
            ? html`<a key=${action.label} class="btn secondary" href=${action.href}
                ...${action.href === "#offices" ? helpFor("start.office_import", { scope: row.id }) : helpFor("start.steps")}>${action.label}</a>`
            : html`<button key=${action.label} type="button" class="btn secondary" disabled=${busy}
                ...${action.path === EXAMPLE_PATH ? helpFor("start.office_example", { scope: row.id })
                  : action.confirm ? helpFor("start.real_models", { scope: row.id }) : helpFor("start.steps")}
                onClick=${() => press(action)}>${action.label}</button>`))}
        </div>
        ${row.actions.some((action) => action.path === EXAMPLE_PATH) && html`<${Help} topic="start.office_example" scope=${row.id} compact=${true} />`}
        ${row.actions.some((action) => action.href === "#offices") && html`<${Help} topic="start.office_import" scope=${row.id} compact=${true} />`}
        ${row.actions.some((action) => action.confirm) && html`<${Help} topic="start.real_models" scope=${row.id} compact=${true} />`}
        ${asking && row.actions.some((action) => action.label === asking.label) && html`<div class="start-confirm" role="alert">
          <p class="small">${asking.note}</p>
          <button type="button" class="btn" disabled=${busy} ...${helpFor("start.real_models", { scope: row.id })} onClick=${() => run(asking)}>${t("start.real_models")}</button>
          <button type="button" class="btn secondary" ...${helpFor("start.real_models", { scope: row.id })} onClick=${() => setAsking(null)}>${t("start.cancel")}</button>
        </div>`}
      </li>`)}
    </ol>
    ${back && html`<div class="start-back">
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("start.real_models", { scope: "back" })} onClick=${() => run(back)}>${back.label}</button>
      <${Help} topic="start.real_models" scope="back" compact=${true} />
    </div>`}
    ${message && html`<p class=${"message small" + (message.kind === "error" ? " error" : "")} role=${message.kind === "error" ? "alert" : "status"}>${message.text}</p>`}
    ${currentMode() !== "simple" && html`<section class="start-times" aria-label=${t("start.times")}>
      <h3 class="start-times-title">${t("start.times")}</h3>
      <${Help} topic="start.times" />
      <pre class="start-times-text">${text || CHECKING_TEXT}</pre>
      <button type="button" class="btn secondary" disabled=${!text} ...${helpFor("start.times")} onClick=${copy}>${t("start.copy")}</button>
      ${copied && html`<span class="muted small" role="status">${copied}</span>`}
    </section>`}
  </div>`;
}
