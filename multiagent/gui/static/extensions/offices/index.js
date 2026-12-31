// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// «Oficinas» (#offices): office scenes, fixes and import/export actions.
import "./i18n.js";
import { html, useEffect, useLayoutEffect, useRef, useState } from "../../vendor/htm-preact-standalone.module.js";
import { apiGet, apiPost } from "../../js/api.js";
import { currentMode, onModeChange } from "../../js/gui-mode.js";
import { t } from "../../js/i18n.js";
import { isRegisteredView, registerHelp, registerView, subscribeRegistry } from "../../js/extensions.js";
import { Help, helpFor } from "../../js/help.js";
import { officeHref, planThreadHref, routeHref } from "../../js/route.js";
import { HELP } from "./help.js";
import { ImportOffice, exportOffice, hasRememberedStage } from "./import.js";
import { CreateOffice, focusIsFree, officeDraft, useOfficeDraft } from "./create.js";
import { ExportAssistant, assistantHeld } from "./export-assistant.js";
import { errorText, exportDownloadedText, exportFileName, exportWarningText, includeCodeVisible } from "./import-model.js";
import { PrivacyPanel } from "./privacy.js";
import {
  createScenePoller,
  degradedMessage,
  officeRows,
  officeStatus,
  sceneTargets,
} from "./model.js";

registerHelp(HELP, "offices");

const LIST_PATH = "/gui/api/offices";
const officePath = (id) => LIST_PATH + "/" + encodeURIComponent(id);
const scenePath = (id) => officePath(id) + "/scene";
const requestError = (error, fallbackKey) => (error && error.message) || t(fallbackKey);
// One import box per place it writes to: a new office, an area of one office or a new version of one office. With another place the
// box starts clean, so the file, the card and the accepted risk of one office are never offered for the next one.
const importKey = ({ into, reimport }) => (into ? "area-" + into : reimport ? "reimport-" + reimport : "new-office");

// UX-T45: the cards are drawn together, once the two first reads of every office arrived or failed (or this long passed), so none
// moves while the person aims at another. Until then the last list drawn stays in view, also after a visit to another page.
const FIRST_READS_MS = 3000;
let lastDrawn = null;

// The ONE notice of an office: everything that is missing, with a link for each team (nothing approves several at once) and the
// way to fix each other step. Only the first one is the main button, and only when it is the office's next step.
function MissingNotice({ status, scope, busy, onImport }) {
  const { teams, steps, teamsText, next } = status;
  if (!teams.length && !steps.length) return null;
  const firstTeam = teams.find((team) => team.href);
  const style = (isFirst) => "btn small" + (isFirst ? "" : " secondary");
  return html`<div class="offices-degraded">
    ${teams.length > 0 && html`<p>${teamsText}</p>
      ${firstTeam && html`<div class="offices-actions">${teams.filter((team) => team.href).map((team) => html`<a key=${team.areaId}
        class=${style(next === "approve" && team === firstTeam)} href=${team.href} ...${helpFor("offices.degraded", { scope })}>
        ${teams.length > 1 && team.name ? t("ext.offices.fix.approve_named", { area: team.name }) : t("ext.offices.fix.approve_team")}</a>`)}</div>`}`}
    ${steps.map((step, index) => html`<div key=${step.code} class="offices-step">
      <p>${step.text}</p>
      ${step.href ? html`<a class=${style(next === "step" && index === 0)} href=${step.href} ...${helpFor("offices.degraded", { scope })}>${step.label}</a>`
        : step.action === "reimport" ? html`<button type="button" class=${style(next === "step" && index === 0)} disabled=${busy}
          ...${helpFor("offices.degraded", { scope })} onClick=${() => onImport()}>${step.label}</button>` : null}
    </div>`)}
    <${Help} topic="offices.degraded" compact=${true} scope=${scope} />
  </div>`;
}

function OfficeAskButton({ officeId, area = null, primary = false }) {
  const scope = area ? "area-" + officeId + "-" + area : "office-" + officeId;
  return html`<div class="offices-session-action">
    <a class=${"btn small" + (primary ? "" : " secondary")} href=${officeHref(officeId, area)} ...${helpFor("offices.ask", { scope })}>
      ${area ? t("ext.offices.ask.area") : t("ext.offices.ask.office")}</a>
    <${Help} topic="offices.ask" compact=${true} scope=${scope} />
  </div>`;
}

function ActionMenu({ scope, items, disabled }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef(null);
  const firstItem = useRef(null);
  // The menu opens with the focus on its first entry, so Esc and Tab work from the keyboard at once.
  useLayoutEffect(() => { if (open) firstItem.current?.focus(); }, [open]);
  const close = () => { setOpen(false); trigger.current?.focus(); };
  // Esc closes the menu from «⋯» as well as from inside it, and the focus goes back to «⋯».
  return html`<div class="offices-menu-wrap" onKeyDown=${(event) => {
      if (event.key === "Escape" && open && !event.defaultPrevented) { event.preventDefault(); close(); }
    }}>
    <button ref=${trigger} type="button" class="btn secondary offices-more" disabled=${disabled}
      aria-label=${t("ext.offices.more_actions")} aria-haspopup="menu" aria-expanded=${open ? "true" : "false"}
      ...${helpFor("offices.more", { scope: scope + "-more" })}
      onClick=${() => setOpen((value) => !value)}>⋯</button>
    <${Help} topic="offices.more" compact=${true} scope=${scope + "-more"} />
    ${open && html`<div class="offices-menu" role="menu">
      ${items.map((item, index) => html`<div key=${item.label} class="offices-menu-item" role="none">
        <button ref=${index === 0 ? firstItem : null} type="button" role="menuitem" disabled=${disabled}
          ...${item.help || helpFor("offices.more", { scope: scope + "-more" })}
          onClick=${() => { close(); item.run(); }}>${item.label}</button>
        ${item.hint}
      </div>`)}
    </div>`}
  </div>`;
}

// One area and the question that removes it: the question sits after the fold, so folding the area does not hide it.
function AreaBlock({ children }) {
  return children;
}

// Advanced mode: the internal names, the model of each member and the server's own words, folded away under each area.
function AreaDetails({ row, members }) {
  return html`<details class="offices-details">
    <summary>${t("ext.offices.details")}</summary>
    <p class="offices-meta">${t("ext.offices.details.id")}: <code>${row.id}</code></p>
    ${row.bundle && html`<p class="offices-meta">${t("ext.offices.details.package")}: <code>${row.bundle}</code></p>`}
    ${row.requirementText && html`<p class="offices-meta">${row.requirementText}</p>`}
    ${row.degraded.map((entry) => html`<p key=${entry.code} class="offices-meta">${entry.code === "team_not_approved"
      ? t("ext.offices.team_not_approved_area", { area: row.title }) : degradedMessage(entry.code)} <code>${entry.code}</code></p>`)}
    ${members.map((member) => html`<p key=${member.key} class="offices-meta"><code>${member.id || member.name}</code> · ${member.line}</p>`)}
  </details>`;
}

function OfficeCard({ office, detail, detailError, scene, offline, token, onImport, onChanged, privacyOpenFor, mode, quiet = false }) {
  const rows = officeRows(scene, detail?.requirements, "simple");
  const simple = mode === "simple";
  const read = officeStatus(office, scene, detail, { offline });
  const status = quiet ? { ...read, next: "" } : read;    // OFA-T11: while an office is being created, the main button is there
  // The model behind each member is an internal name: only «Details» reads it.
  const technical = simple ? [] : officeRows(scene, detail?.requirements, mode).filter((row) => row.kind === "member");
  const asksFirst = status.next === "ask";
  const [busy, setBusy] = useState(false);
  const [includeCode, setIncludeCode] = useState(false);
  const [message, setMessage] = useState(null);
  const [removing, setRemoving] = useState(null);
  const [privacyOpen, setPrivacyOpen] = useState(false);
  const [assistantOpen, setAssistantOpen] = useState(() => assistantHeld(office.id));
  const showIncludeCode = includeCodeVisible(mode);
  const officeScope = office.id;

  useEffect(() => setPrivacyOpen(privacyOpenFor === office.id), [privacyOpenFor, office.id]);

  async function doExport(area = null) {
    if (busy) return;
    setBusy(true);
    setMessage(null);
    try {
      const payload = await exportOffice({ token, officeId: office.id, area, includeCode, post: apiPost });
      const warnings = Array.isArray(payload.warnings) ? payload.warnings.map(exportWarningText) : [];
      setMessage({ kind: "ok", text: warnings.length
        ? warnings.join(" ")
        : exportDownloadedText(exportFileName(payload)) });
    } catch (error) {
      setMessage({ kind: "error", text: errorText(error?.details?.reason || (error?.status === 413 ? "zip_too_large" : ""),
        error?.details) });
    } finally {
      setBusy(false);
    }
  }

  async function doRemove(area = null) {
    if (busy) return;
    setBusy(true);
    setMessage(null);
    try {
      const path = officePath(office.id) + (area ? "/areas/" + encodeURIComponent(area) : "") + "/remove";
      const result = await apiPost(path, token, {});
      if (result?.kept_data !== true) throw new Error(t("ext.offices.error.removal_data_not_kept"));
      setRemoving(null);
      onChanged();
    } catch (error) {
      setMessage({ kind: "error", text: errorText(error?.details?.reason || "", error?.details) });
    } finally {
      setBusy(false);
    }
  }

  function removeConfirmation(scope, area = null) {
    const helpScope = officeScope + "-" + scope;
    return removing === scope && html`<div class="offices-remove-confirm" role="alert">
      <p class="small">${t("ext.offices.remove_notice")}</p>
      <button type="button" class="btn" disabled=${busy} ...${helpFor("offices.remove", { scope: helpScope })}
        onClick=${() => doRemove(area)}>${t("ext.offices.remove.button")}</button>
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("offices.remove", { scope: helpScope })}
        onClick=${() => setRemoving(null)}>${t("ext.offices.cancel")}</button>
      <${Help} topic="offices.remove" compact=${true} scope=${helpScope} />
    </div>`;
  }

  return html`<article class="offices-card" aria-label=${office.name}>
    <div class="offices-card-head">
      <p class="offices-title">${office.name}</p>
      <span class=${"offices-office-state is-" + status.kind} role="status">${status.label}</span>
    </div>
    ${detailError && html`<p class="message error small" role="alert">${detailError}</p>`}
    <${MissingNotice} status=${status} scope=${officeScope} busy=${busy} onImport=${() => onImport({ reimport: office.id })} />
    <${OfficeAskButton} officeId=${office.id} primary=${asksFirst} />
    ${scene && html`<div class="offices-rows">
      ${rows.map((row) => row.kind === "orchestrator"
        ? html`<div key=${row.key} class="offices-row offices-coordinator">
            <div class="offices-row-main">
              <strong>${row.title}</strong><span class="offices-state">${row.label}</span>
            </div>
            ${row.plan && html`<p class="offices-meta">${t("ext.offices.plan.summary", { tasks: row.plan.tasks })} ·
              <a href=${planThreadHref(row.plan.proposal_id)} ...${helpFor("offices.plan")}>${t("ext.offices.plan.open")}</a></p>
              <${Help} topic="offices.plan" compact=${true} />`}
            <${Help} topic="offices.member_state" compact=${true} />
          </div>`
        : row.kind === "area" ? html`<${AreaBlock} key=${row.key}><details class="offices-row offices-area">
              <summary class="offices-area-summary"><strong>${row.title}</strong><span class="offices-state">${row.label}</span>
                <${OfficeAskButton} officeId=${office.id} area=${row.id} />
              </summary>
              <p class="offices-meta">${t("ext.offices.level.label")}: ${row.level}</p>
              <${Help} topic="offices.levels" compact=${true} />
              ${row.coverage && html`<p class="offices-meta">${row.coverage}</p>`}
              ${row.permissions && html`<p class="offices-meta">${row.permissions}</p><${Help} topic="offices.declared" compact=${true} />`}
              <${ActionMenu} scope=${officeScope + "-" + row.id} items=${[
                { label: t("ext.offices.export.area"), run: () => doExport(row.id), help: helpFor("offices.export", { scope: officeScope + "-" + row.id }),
                  hint: html`<${Help} topic="offices.export" compact=${true} scope=${officeScope + "-" + row.id} />` },
                { label: t("ext.offices.remove.button"), run: () => setRemoving("area:" + row.id), help: helpFor("offices.remove", { scope: officeScope + "-" + row.id }),
                  hint: html`<${Help} topic="offices.remove" compact=${true} scope=${officeScope + "-" + row.id} />` },
              ]} disabled=${busy} />
              ${rows.filter((member) => member.kind === "member" && member.areaId === row.id)
                .map((member) => html`<div key=${member.key} class="offices-row offices-member">
                  <div class="offices-row-main"><strong>${member.title}</strong><span class="offices-state">${member.label}</span></div>
                  <p class="offices-meta">${member.line}</p>
                  <${Help} topic="offices.member_state" compact=${true} />
                </div>`)}
              ${!simple && html`<${AreaDetails} row=${row} members=${technical.filter((member) => member.areaId === row.id)} />`}
            </details>${removeConfirmation("area:" + row.id, row.id)}</${AreaBlock}>`
          : null)}
    </div>`}
    ${scene && scene.truncated && html`<p class="muted small">${t("ext.offices.recent_data")}</p>`}
    <div class="offices-actions offices-office-actions">
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("offices.import_office", { scope: officeScope + "-add-area" })}
        onClick=${() => onImport({ into: office.id })}>${t("ext.offices.add_area")}</button>
      <${Help} topic="offices.import_office" compact=${true} scope=${officeScope + "-add-area"} />
      <${ActionMenu} scope=${officeScope} items=${[
        { label: t("ext.offices.export.office"), run: () => doExport(), help: helpFor("offices.export", { scope: officeScope }),
          hint: html`<${Help} topic="offices.export" compact=${true} scope=${officeScope} />` },
        { label: t("ext.offices.xa.entry"), run: () => setAssistantOpen((open) => !open), help: helpFor("offices.export_assistant", { scope: officeScope }),
          hint: html`<${Help} topic="offices.export_assistant" compact=${true} scope=${officeScope} />` },
        { label: t("ext.offices.reimport"), run: () => onImport({ reimport: office.id }), help: helpFor("offices.import_office", { scope: officeScope + "-reimport" }),
          hint: html`<${Help} topic="offices.import_office" compact=${true} scope=${officeScope + "-reimport"} />` },
        { label: t("ext.offices.privacy.button"), run: () => setPrivacyOpen((open) => !open), help: helpFor("offices.privacy", { scope: officeScope }),
          hint: html`<${Help} topic="offices.privacy" compact=${true} scope=${officeScope} />` },
        { label: t("ext.offices.remove.button"), run: () => setRemoving("office"), help: helpFor("offices.remove", { scope: officeScope }),
          hint: html`<${Help} topic="offices.remove" compact=${true} scope=${officeScope} />` },
      ]} disabled=${busy} />
    </div>
    ${privacyOpen && html`<${PrivacyPanel} token=${token} officeId=${office.id} name=${office.name} areas=${detail?.areas || []}
      onClose=${() => setPrivacyOpen(false)} />`}
    ${assistantOpen && html`<${ExportAssistant} token=${token} officeId=${office.id}
      onClose=${() => setAssistantOpen(false)} />`}
    ${showIncludeCode && html`<label class="check-inline offices-include-code">
      <input type="checkbox" checked=${includeCode} disabled=${busy} ...${helpFor("offices.include_code", { scope: officeScope })}
        onChange=${(event) => setIncludeCode(event.target.checked)} />
      ${t("ext.offices.include_code")}
    </label>
    <${Help} topic="offices.include_code" compact=${true} scope=${officeScope} />`}
    ${removeConfirmation("office")}
    ${message && html`<p class=${"message small" + (message.kind === "error" ? " error" : "")}
      role=${message.kind === "error" ? "alert" : "status"}>${message.text}</p>`}
  </article>`;
}

export function OfficesView({ token, route }) {
  const [mode, setMode] = useState(currentMode);
  const [planAvailable, setPlanAvailable] = useState(() => isRegisteredView("floor_plan"));
  const [offices, setOffices] = useState(null);
  const [details, setDetails] = useState({});
  const [detailErrors, setDetailErrors] = useState({});
  const [scenes, setScenes] = useState({});
  const [offline, setOffline] = useState({});
  const [waited, setWaited] = useState(false);
  const [listError, setListError] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);
  // Back from #approvals with a plain import open, the card is there without pressing anything.
  const [importTarget, setImportTarget] = useState(() => (hasRememberedStage() ? {} : null));
  const privacyOpenFor = route?.id || null;
  // OFA-T11: «Create an office». What it holds lives in create.js, so it is still there after a visit to another tab.
  const creating = useOfficeDraft((state) => state.open);
  const justInstalled = useOfficeDraft((state) => Boolean(state.done));    // the panel only has the way into the office that was installed
  const [installed, setInstalled] = useState("");
  const createEntry = useRef(null);
  const installedNotice = useRef(null);
  const pressed = useRef(false);    // opened by a press: only then the panel takes the focus when it appears
  useLayoutEffect(() => { if (installed && focusIsFree()) installedNotice.current?.focus(); }, [installed]);

  useEffect(() => onModeChange(setMode), []);
  useEffect(() => subscribeRegistry(() => setPlanAvailable(isRegisteredView("floor_plan"))), []);

  const readOnce = ({ id }) => (Object.hasOwn(scenes, id) || Object.hasOwn(offline, id))
    && (Object.hasOwn(details, id) || Object.hasOwn(detailErrors, id));
  const ready = offices !== null && (waited || offices.every(readOnce));
  const read = { token, offices, details, detailErrors, scenes, offline };
  const kept = lastDrawn?.token === token ? lastDrawn : null;
  const shown = ready ? read : kept || { offices: null };
  // `token` is not in the list below on purpose: when it changes, these are still the reads of the one before. An empty list is not
  // kept: it would say «no offices» while the first one, just installed, is being read.
  useLayoutEffect(() => { if (ready) lastDrawn = offices.length ? read : null; },
    [ready, offices, details, detailErrors, scenes, offline]);

  useEffect(() => {
    let active = true;
    let timer;
    setOffices(null);
    setDetails({});
    setDetailErrors({});
    setScenes({});
    setOffline({});
    setWaited(false);
    setListError("");
    async function load() {
      let rows = kept?.offices;
      try {
        const answer = await apiGet(LIST_PATH, token);
        rows = Array.isArray(answer?.offices) ? answer.offices : [];
      } catch (error) {
        if (active) setListError(requestError(error, "ext.offices.error.read_list"));
        if (!rows) return;    // the offices in view are read again, so their cards say whether they still answer
      }
      if (!active) return;
      setOffices(rows);
      timer = setTimeout(() => setWaited(true), FIRST_READS_MS);
      for (const { id } of rows) {
        apiGet(officePath(id), token).then(
          (detail) => { if (active) setDetails((current) => ({ ...current, [id]: detail })); },
          (error) => {
            if (active) setDetailErrors((current) => ({ ...current, [id]: requestError(error, "ext.offices.error.read_office") }));
          });
      }
    }
    load();
    return () => { active = false; clearTimeout(timer); };
  }, [token, refreshKey]);

  useEffect(() => {
    const ids = sceneTargets(offices);
    if (!ids.length) return undefined;
    let active = true;
    const pollers = ids.map((id) => {
      const poller = createScenePoller({
        fetchScene: () => apiGet(scenePath(id), token),
        onScene: (scene) => {
          if (!active) return;
          setScenes((current) => ({ ...current, [id]: scene }));
          setOffline((current) => ({ ...current, [id]: false }));
        },
        onFailure: () => {
          if (active) setOffline((current) => ({ ...current, [id]: true }));
        },
        isVisible: () => typeof document === "undefined" || !document.hidden,
      });
      poller.start();
      return poller;
    });
    const onVisible = () => {
      if (typeof document === "undefined" || !document.hidden) {
        for (const poller of pollers) void poller.refresh();
      }
    };
    if (typeof document !== "undefined") document.addEventListener("visibilitychange", onVisible);
    return () => {
      active = false;
      if (typeof document !== "undefined") document.removeEventListener("visibilitychange", onVisible);
      for (const poller of pollers) poller.stop();
    };
  }, [offices, token]);

  const importing = importTarget !== null && !creating;    // one panel at a time
  const startImport = (target = {}) => { officeDraft.close(); setInstalled(""); setImportTarget(target); };
  const closeCreate = () => {
    setInstalled("");
    pressed.current = false;
    officeDraft.close();
    createEntry.current?.focus();
  };
  const toggleCreate = () => {
    if (creating && !justInstalled) { closeCreate(); return; }
    setInstalled("");
    pressed.current = true;
    setImportTarget(null);
    officeDraft.open();
  };
  const createdOffice = (name) => {
    setInstalled(t("ext.offices.create.installed", { name }));
    setRefreshKey((current) => current + 1);
  };
  // An answer that arrives for an office the box no longer shows refreshes the list, and leaves the box of the other office open.
  const finishImport = (key) => {
    setImportTarget((current) => (current && importKey(current) === key ? null : current));
    setRefreshKey((current) => current + 1);
  };
  return html`<section class="offices-view" aria-label=${t("ext.offices.title")}>
    ${mode === "simple" && planAvailable && shown.offices?.length > 0 && html`<nav class="floor-plan-tabs offices-tabs" aria-label=${t("ext.floor_plan.tabs")}>
      <a class="btn floor-plan-tab is-current" href=${routeHref("offices")} aria-current="page" ...${helpFor("offices.tabs", { scope: "tab-list" })}>${t("ext.floor_plan.tab.list")}</a>
      <a class="btn secondary floor-plan-tab" href=${routeHref("floor_plan", shown.offices[0].id)} ...${helpFor("offices.tabs", { scope: "tab-plan" })}>${t("ext.floor_plan.tab.plan")}</a>
      <${Help} topic="offices.tabs" compact=${true} scope="tab-list" />
      <${Help} topic="offices.tabs" compact=${true} scope="tab-plan" />
    </nav>`}
    <div class="offices-entries">
      <div class="offices-actions offices-create-entry">
        <button ref=${createEntry} type="button" class=${"btn" + (shown.offices?.length === 0 && !creating && !importing ? "" : " secondary")} aria-expanded=${creating && !justInstalled ? "true" : "false"}
          ...${helpFor("offices.create", { scope: "entry" })} onClick=${toggleCreate}>${t("ext.offices.create.button")}</button>
        <${Help} topic="offices.create" compact=${true} scope="entry" />
      </div>
      <div class="offices-actions offices-import-entry">
        <button type="button" class="btn secondary" ...${helpFor("offices.import_office", { scope: "import-office" })} onClick=${() => mode === "simple" && importing ? setImportTarget(null) : startImport()}>
          ${t("ext.offices.import.button")}</button>
        <${Help} topic="offices.import_office" compact=${true} scope="import-office" />
      </div>
    </div>
    ${!creating && officeDraft.hasWork() && html`<p class="muted small offices-create-saved">${t("ext.offices.create.saved")}</p>`}
    ${installed && html`<p class="message small offices-create-installed" role="status" tabIndex="-1" ref=${installedNotice}>${installed}</p>`}
    ${creating && html`<${CreateOffice} token=${token} focusFirst=${pressed.current} onClose=${closeCreate} onInstalled=${createdOffice} />`}
    ${importing && html`<${ImportOffice} key=${importKey(importTarget)} token=${token} into=${importTarget.into || null}
      reimport=${importTarget.reimport || null} onDone=${() => finishImport(importKey(importTarget))} />`}
    ${listError && html`<p class="message error" role="alert">${listError}</p>`}
    ${shown.offices === null && !listError && html`<p class="muted" role="status">${t("ext.offices.loading")}</p>`}
    ${shown.offices?.length === 0 && !creating && html`<div class="offices-empty" role="status">
      <p>${t("ext.offices.empty")}</p><p>${t("ext.offices.empty_what")}</p></div>`}
    ${shown.offices?.length > 0 && html`<div class="offices-list">
      ${shown.offices.map((office) => html`<${OfficeCard} key=${office.id} office=${office}
        detail=${shown.details[office.id]} detailError=${shown.detailErrors[office.id]}
        scene=${shown.scenes[office.id]} offline=${Boolean(shown.offline[office.id])} token=${token}
        mode=${mode} quiet=${creating}
        onImport=${startImport} onChanged=${() => setRefreshKey((current) => current + 1)}
        privacyOpenFor=${privacyOpenFor} />`)}
    </div>`}
  </section>`;
}

registerView({
  id: "offices",
  label: () => t("ext.offices.title"),
  topic: "offices.view",
  component: OfficesView,
  order: 30,
  owner: "offices",
  group: "primary",
  icon: "building",
  mode: "simple",
});
