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
import { officeHref, planThreadHref, routeHref, teamThreadHref } from "../../js/route.js";
import { HELP } from "./help.js";
import { ImportOffice, exportOffice, hasRememberedStage } from "./import.js";
import { ExportAssistant, assistantHeld } from "./export-assistant.js";
import { errorText, exportDownloadedText, exportFileName, exportWarningText, includeCodeVisible } from "./import-model.js";
import { PrivacyPanel } from "./privacy.js";
import {
  createScenePoller,
  degradedAction,
  degradedMessage,
  officeRows,
  officeWorks,
  sceneTargets,
} from "./model.js";

registerHelp(HELP, "offices");

const LIST_PATH = "/gui/api/offices";
const officePath = (id) => LIST_PATH + "/" + encodeURIComponent(id);
const scenePath = (id) => officePath(id) + "/scene";
const requestError = (error, fallbackKey) => (error && error.message) || t(fallbackKey);

function fixHref(entry, action) {
  const prefix = "#new/team/";
  if (entry.code === "team_not_approved" && action.href?.startsWith(prefix)) {
    return teamThreadHref(action.href.slice(prefix.length));
  }
  return action.href;
}

function DegradedLine({ entry, simple, areaName = "" }) {
  const action = degradedAction(entry);
  const href = fixHref(entry, action);
  // An area with a name of its own says whose team it is; one without keeps the plain sentence, never «the Area area».
  const message = entry.code === "team_not_approved" && areaName
    ? t("ext.offices.team_not_approved_area", { area: areaName }) : degradedMessage(entry.code);
  return html`<li class="offices-degraded">
    <span>${t("ext.offices.degraded.prefix", { message })}</span>
    ${!simple && html`<code class="small">${entry.code}</code>`}
    ${href ? html`<a class="btn secondary small" href=${href} ...${helpFor("offices.degraded")}>${action.label}</a>`
      : action.action === "reimport" ? html`<span class="muted small">${action.label}</span>` : null}
    <${Help} topic="offices.degraded" compact=${true} />
  </li>`;
}

function OfficeAskButton({ officeId, area = null }) {
  const scope = area ? "area-" + officeId + "-" + area : "office-" + officeId;
  return html`<div class="offices-session-action">
    <a class="btn secondary small" href=${officeHref(officeId, area)} ...${helpFor("offices.ask", { scope })}>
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
      ${items.map((item, index) => html`<button key=${item.label} ref=${index === 0 ? firstItem : null} type="button"
        role="menuitem" disabled=${disabled} ...${item.help || helpFor("offices.more", { scope: scope + "-more" })}
        onClick=${() => { close(); item.run(); }}>${item.label}</button>`)}
    </div>`}
  </div>`;
}

// One area and the question that removes it: the question sits after the fold, so folding the area does not hide it.
function AreaBlock({ children }) {
  return children;
}

function OfficeCard({ office, detail, detailError, scene, offline, token, onImport, onChanged, privacyOpenFor, mode }) {
  const rows = officeRows(scene, detail?.requirements, mode);
  const simple = mode === "simple";
  // Simple mode: a team waiting for approval is said in plain words beside the office actions, outside the folded areas,
  // with its «Approve the team» link when the scene gives one and as plain text when it does not.
  const areaNames = new Map((Array.isArray(scene?.areas) ? scene.areas : []).map((area) => [area.id, typeof area.name === "string" ? area.name.trim() : ""]));
  const teamNotices = simple ? rows.filter((row) => row.kind === "area").flatMap((row) => row.degraded
    .filter((entry) => entry.code === "team_not_approved").map((entry, index) => ({ key: row.id + ":" + index, entry, areaName: areaNames.get(row.id) || "" }))) : [];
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
      <span class=${"offices-office-state" + (officeWorks(office, scene) ? " is-ok" : " is-degraded")}>
        ${officeWorks(office, scene) ? t("ext.offices.state.ready") : t("ext.offices.state.degraded")}
      </span>
    </div>
    <${OfficeAskButton} officeId=${office.id} />
    ${detailError && html`<p class="message error small" role="alert">${detailError}</p>`}
    ${offline && html`<p class="message error small" role="status">${t("ext.offices.offline")}</p>`}
    ${!scene && !offline && !detailError && html`<p class="muted small" role="status">${t("ext.offices.loading_state")}</p>`}
    ${scene && html`<div class="offices-rows">
      ${rows.map((row) => row.kind === "orchestrator"
        ? html`<div key=${row.key} class="offices-row offices-coordinator">
            <div class="offices-row-main">
              <strong>${row.name}</strong><span class="offices-state">${row.label}</span>
            </div>
            ${row.plan && html`<p class="offices-meta">${t("ext.offices.plan.summary", { tasks: row.plan.tasks })} ·
              <a href=${planThreadHref(row.plan.proposal_id)} ...${helpFor("offices.plan")}>${t("ext.offices.plan.open")}</a></p>
              <${Help} topic="offices.plan" compact=${true} />`}
            <${Help} topic="offices.member_state" compact=${true} />
          </div>`
        : row.kind === "area"
          ? simple ? html`<${AreaBlock} key=${row.key}><details class="offices-row offices-area">
              <summary class="offices-area-summary"><strong>${row.name}</strong><span class="offices-state">${row.label}</span>
                <${OfficeAskButton} officeId=${office.id} area=${row.id} />
              </summary>
              <p class="offices-meta">${t("ext.offices.level.label")}: ${row.level}</p>
              <${Help} topic="offices.levels" compact=${true} />
              ${row.requirementText && html`<p class="offices-meta">${row.requirementText}</p>`}
              ${row.permissions && html`<p class="offices-meta">${row.permissions}</p><${Help} topic="offices.declared" compact=${true} />`}
              <${ActionMenu} scope=${officeScope + "-" + row.id} items=${[
                { label: t("ext.offices.export.area"), help: helpFor("offices.export", { scope: officeScope + "-" + row.id }), run: () => doExport(row.id) },
                { label: t("ext.offices.remove.button"), help: helpFor("offices.remove", { scope: officeScope + "-" + row.id }), run: () => setRemoving("area:" + row.id) },
              ]} disabled=${busy} />
              ${row.degraded.some((entry) => entry.code !== "team_not_approved") && html`<ul class="offices-degraded-list">
                ${row.degraded.filter((entry) => entry.code !== "team_not_approved").map((entry) => html`<${DegradedLine} key=${entry.code} entry=${entry} simple=${simple} />`)}
              </ul>`}
              ${rows.filter((member) => member.kind === "member" && member.key.startsWith("member:" + row.id + ":"))
                .map((member) => html`<div key=${member.key} class="offices-row offices-member">
                  <div class="offices-row-main"><strong>${member.name}</strong><span class="offices-state">${member.label}</span></div>
                  <p class="offices-meta">${member.line}</p>
                  <${Help} topic="offices.member_state" compact=${true} />
                </div>`)}
            </details>${removeConfirmation("area:" + row.id, row.id)}</${AreaBlock}>`
          : html`<div key=${row.key} class="offices-row offices-area">
              <div class="offices-row-main">
                <strong>${row.name}</strong><span class="offices-state">${row.label}</span>
              </div>
              <p class="offices-meta">${t("ext.offices.level.label")}: ${row.level}</p>
              <${Help} topic="offices.levels" compact=${true} />
              ${row.requirementText && html`<p class="offices-meta">${row.requirementText}</p>`}
              <${OfficeAskButton} officeId=${office.id} area=${row.id} />
              ${row.permissions && html`<p class="offices-meta">${row.permissions}</p><${Help} topic="offices.declared" compact=${true} />`}
              <div class="offices-actions">
                <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("offices.export", { scope: officeScope + "-" + row.id })}
                  onClick=${() => doExport(row.id)}>${t("ext.offices.export.area")}</button>
                <${Help} topic="offices.export" compact=${true} scope=${officeScope + "-" + row.id} />
                <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("offices.remove", { scope: officeScope + "-" + row.id })}
                  onClick=${() => setRemoving("area:" + row.id)}>${t("ext.offices.remove.button")}</button>
                <${Help} topic="offices.remove" compact=${true} scope=${officeScope + "-" + row.id} />
              </div>
              ${removeConfirmation("area:" + row.id, row.id)}
              ${row.degraded.length > 0 && html`<ul class="offices-degraded-list">
                ${row.degraded.map((entry) => html`<${DegradedLine} key=${entry.code} entry=${entry} simple=${simple} />`)}
              </ul>`}
            </div>`
          : simple ? null : html`<div key=${row.key} class="offices-row offices-member">
              <div class="offices-row-main">
                <strong>${row.name}</strong><span class="offices-state">${row.label}</span>
              </div>
              <p class="offices-meta">${row.line}</p>
              <${Help} topic="offices.member_state" compact=${true} />
            </div>`)}
    </div>`}
    ${simple && scene && scene.truncated && html`<p class="muted small">${t("ext.offices.recent_data")}</p>`}
    ${simple ? html`<div class="offices-actions offices-office-actions">
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("offices.import_office", { scope: officeScope + "-add-area" })}
        onClick=${() => onImport({ into: office.id })}>${t("ext.offices.add_area")}</button>
      <${ActionMenu} scope=${officeScope} items=${[
        { label: t("ext.offices.export.office"), help: helpFor("offices.export", { scope: officeScope }), run: () => doExport() },
        { label: t("ext.offices.xa.entry"), help: helpFor("offices.export_assistant", { scope: officeScope }), run: () => setAssistantOpen((open) => !open) },
        { label: t("ext.offices.reimport"), help: helpFor("offices.import_office", { scope: officeScope }), run: () => onImport({ reimport: office.id }) },
        { label: t("ext.offices.privacy.button"), help: helpFor("offices.privacy", { scope: officeScope }), run: () => setPrivacyOpen((open) => !open) },
        { label: t("ext.offices.remove.button"), help: helpFor("offices.remove", { scope: officeScope }), run: () => setRemoving("office") },
      ]} disabled=${busy} />
    </div>
    ${teamNotices.length > 0 && html`<ul class="offices-degraded-list offices-team-notices">
      ${teamNotices.map(({ key, entry, areaName }) => html`<${DegradedLine} key=${key} entry=${entry} simple=${simple} areaName=${areaName} />`)}
    </ul>`}` : html`    <div class="offices-actions offices-office-actions">
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("offices.export", { scope: officeScope })}
        onClick=${() => doExport()}>${t("ext.offices.export.office")}</button>
      <${Help} topic="offices.export" compact=${true} scope=${officeScope} />
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("offices.export_assistant", { scope: officeScope })}
        onClick=${() => setAssistantOpen((open) => !open)}>${t("ext.offices.xa.entry")}</button>
      <${Help} topic="offices.export_assistant" compact=${true} scope=${officeScope} />
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("offices.import_office", { scope: officeScope + "-reimport" })}
        onClick=${() => onImport({ reimport: office.id })}>${t("ext.offices.reimport")}</button>
      <${Help} topic="offices.import_office" compact=${true} scope=${officeScope + "-reimport"} />
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("offices.import_office", { scope: officeScope + "-add-area" })}
        onClick=${() => onImport({ into: office.id })}>${t("ext.offices.add_area")}</button>
      <${Help} topic="offices.import_office" compact=${true} scope=${officeScope + "-add-area"} />
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("offices.privacy", { scope: officeScope })}
        onClick=${() => setPrivacyOpen((open) => !open)}>${t("ext.offices.privacy.button")}</button>
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("offices.remove", { scope: officeScope })}
        onClick=${() => setRemoving("office")}>${t("ext.offices.remove.button")}</button>
      <${Help} topic="offices.privacy" compact=${true} scope=${officeScope} />
      <${Help} topic="offices.remove" compact=${true} scope=${officeScope} />
    </div>`}
    ${privacyOpen && html`<${PrivacyPanel} token=${token} officeId=${office.id} areas=${detail?.areas || []}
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
  const emptyAutoOpened = useRef(false);
  const [offices, setOffices] = useState(null);
  const [details, setDetails] = useState({});
  const [detailErrors, setDetailErrors] = useState({});
  const [scenes, setScenes] = useState({});
  const [offline, setOffline] = useState({});
  const [listError, setListError] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);
  // Back from #approvals with a plain import open, the card is there without pressing anything.
  const [importTarget, setImportTarget] = useState(() => (hasRememberedStage() ? {} : null));
  const privacyOpenFor = route?.id || null;

  useEffect(() => onModeChange(setMode), []);
  useEffect(() => subscribeRegistry(() => setPlanAvailable(isRegisteredView("floor_plan"))), []);
  useEffect(() => {
    if (offices?.length > 0) emptyAutoOpened.current = false;
    if (mode === "simple" && offices?.length === 0 && !emptyAutoOpened.current) {
      emptyAutoOpened.current = true;
      setImportTarget((target) => target === null ? {} : target);
    }
  }, [mode, offices]);

  useEffect(() => {
    let active = true;
    setOffices(null);
    setDetails({});
    setDetailErrors({});
    setScenes({});
    setOffline({});
    setListError("");
    async function load() {
      let rows;
      try {
        const answer = await apiGet(LIST_PATH, token);
        rows = Array.isArray(answer?.offices) ? answer.offices : [];
      } catch (error) {
        if (active) setListError(requestError(error, "ext.offices.error.read_list"));
        return;
      }
      if (!active) return;
      setOffices(rows);
      if (!rows.length) return;
      const results = await Promise.all(rows.map(async (office) => {
        try {
          return [office.id, await apiGet(officePath(office.id), token), ""];
        } catch (error) {
          return [office.id, null, requestError(error, "ext.offices.error.read_office")];
        }
      }));
      if (!active) return;
      setDetails(Object.fromEntries(results.map(([id, detail]) => [id, detail])));
      setDetailErrors(Object.fromEntries(results.filter(([, , error]) => error).map(([id, , error]) => [id, error])));
    }
    load();
    return () => { active = false; };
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

  const startImport = (target = {}) => setImportTarget(target);
  const finishImport = () => {
    setImportTarget(null);
    setRefreshKey((current) => current + 1);
  };
  return html`<section class="offices-view" aria-label=${t("ext.offices.title")}>
    ${mode === "simple" && planAvailable && offices?.length > 0 && html`<nav class="floor-plan-tabs offices-tabs" aria-label=${t("ext.floor_plan.tabs")}>
      <a class="btn floor-plan-tab is-current" href=${routeHref("offices")} aria-current="page" ...${helpFor("offices.tabs", { scope: "tab-list" })}>${t("ext.floor_plan.tab.list")}</a>
      <a class="btn secondary floor-plan-tab" href=${routeHref("floor_plan", offices[0].id)} ...${helpFor("offices.tabs", { scope: "tab-plan" })}>${t("ext.floor_plan.tab.plan")}</a>
      <${Help} topic="offices.tabs" compact=${true} scope="tab-list" />
      <${Help} topic="offices.tabs" compact=${true} scope="tab-plan" />
    </nav>`}
    <div class="offices-actions offices-import-entry">
      <button type="button" class="btn" ...${helpFor("offices.import_office", { scope: "import-office" })} onClick=${() => mode === "simple" ? setImportTarget((target) => target === null ? {} : null) : startImport()}>
        ${t("ext.offices.import.button")}</button>
      <${Help} topic="offices.import_office" compact=${true} scope="import-office" />
    </div>
    ${importTarget !== null && html`<${ImportOffice} token=${token} into=${importTarget.into || null}
      reimport=${importTarget.reimport || null} onDone=${finishImport} />`}
    ${listError && html`<p class="message error" role="alert">${listError}</p>`}
    ${offices === null && !listError && html`<p class="muted" role="status">${t("ext.offices.loading")}</p>`}
    ${offices && offices.length === 0 && html`<p class="offices-empty" role="status">${t("ext.offices.empty")}</p>`}
    ${offices && offices.length > 0 && html`<div class="offices-list">
      ${offices.map((office) => html`<${OfficeCard} key=${office.id} office=${office}
        detail=${details[office.id]} detailError=${detailErrors[office.id]}
        scene=${scenes[office.id]} offline=${Boolean(offline[office.id])} token=${token}
        mode=${mode}
        onImport=${startImport} onChanged=${() => setRefreshKey((current) => current + 1)}
        privacyOpenFor=${privacyOpenFor} />`)}
    </div>`}
  </section>`;
}

registerView({
  id: "offices",
  label: t("ext.offices.title"),
  topic: "offices.view",
  component: OfficesView,
  order: 30,
  owner: "offices",
  group: "primary",
  icon: "building",
  mode: "simple",
});
