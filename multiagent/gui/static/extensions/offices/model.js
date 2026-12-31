// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Pure view data helpers for Offices; no DOM, storage, or network access.
import { currentLanguage, t } from "../../js/i18n.js";
import { currentMode, modeKey } from "../../js/gui-mode.js";
import { knownAppName } from "../../js/app-names.js";
import { JOB_LABELS } from "../../js/job-state.js";
import { teamThreadHref } from "../../js/route.js";

export const POLL_MS = 4000;
export const LEVEL_TEXT = Object.freeze({
  get non_sensitive() { return t("ext.offices.level.normal"); },
  get sensitive() { return t("ext.offices.level.sensitive"); },
  get restricted() { return t("ext.offices.level.local_only"); },
  get none() { return t("ext.offices.level.none"); },
});
export const EMPTY_TEXT = () => t("ext.offices.empty");
export const OFFLINE_TEXT = () => t("ext.offices.offline");

const PERMISSION_TEXT = Object.freeze({
  read: () => t("ext.offices.permission.read"),
  write: () => t("ext.offices.permission.write"),
  destructive: () => t("ext.offices.permission.destructive"),
  external: () => t("ext.offices.permission.external"),
});

const DEGRADED_TEXT = Object.freeze({
  team_not_approved: "ext.offices.team_not_approved",
  requirement_missing: "ext.offices.degraded.requirement_missing",
  installed_bundle_changed: "ext.offices.degraded.bundle_changed",
  bundle_not_installed: "ext.offices.degraded.bundle_missing",
});

// OFA-T08: the server sends its Spanish text with every state and fix; the page shows its own text by `state` and by `code`,
// and keeps the server text only for a value it does not know.
const STATE_TEXT = Object.freeze({
  idle: "ext.offices.member.free",
  done: "ext.offices.state.done",
  cancelled: "ext.offices.state.cancelled",
  failed: "ext.offices.state.failed",
  review: "ext.offices.state.review",
  changes: "ext.offices.state.changes",
  doing: "ext.offices.state.doing",
  todo: "ext.offices.state.todo",
  blocked: "ext.offices.state.blocked",
  ready: "ext.offices.state.ready",
});

const FIX_TEXT = Object.freeze({
  installed_bundle_changed: "ext.offices.fix.reimport",
  bundle_not_installed: "ext.offices.fix.reimport",
  team_not_approved: "ext.offices.fix.approve_team",
  requirement_missing: "ext.offices.fix.connect_agent",
});

// UX-T39: `jobState` is the optional field that says what the job of that state is doing; its words are those of every list.
export function stateText(state, serverLabel, jobState) {
  if (Object.hasOwn(JOB_LABELS, jobState)) return JOB_LABELS[jobState].text;
  const key = Object.hasOwn(STATE_TEXT, state) ? STATE_TEXT[state] : null;
  if (key) return t(key);
  return typeof serverLabel === "string" && serverLabel ? serverLabel : t("ext.offices.member.free");
}

// OFA-T10: the page never shows an internal name. `menu_writer` reads "Menu writer"; the raw name stays inside «Details».
export function declarationName(value) {
  const title = String(value || "").replace(/([a-z0-9])([A-Z])/g, "$1 $2").replace(/[_-]+/g, " ").trim();
  return title ? title[0].toUpperCase() + title.slice(1) : "";
}

// The name a person gave stays as written; a value that is the id itself, or looks like one (snake_case, kebab-case), is spelled out.
export function displayName(name, id, fallback) {
  const text = typeof name === "string" ? name.trim() : "";
  if (!text) return fallback;
  return text === id || /^[a-z0-9]+(?:[_-]+[a-z0-9]+)+$/.test(text) ? declarationName(text) : text;
}

// "Menu and Shopping" in the language of the page.
export function joinNames(names) {
  return new Intl.ListFormat(currentLanguage(), { type: "conjunction" }).format(names);
}

export function levelText(value) {
  return LEVEL_TEXT[value || "none"] || LEVEL_TEXT.none;
}

// GUI5-T31b: `member.worker` is the model id of the last step of the run (run_steps.model_id), not an executor id. The app is
// read from the family the id starts with ("ollama:llama3" -> Ollama, "gemini-pro" -> Gemini). GUI5-T31c: the names come from the
// shared map of js/app-names.js.
// The name of the app that works, or "" when the id is not recognised, so the caller can show a plain label and never the id.
// The text that an app wrote for a person is signed "human:app:claude_cli:…".
export function appNameFromModel(modelId) {
  const family = /^(?:human:app:)?([a-z]+)/.exec(String(modelId || "").trim().toLowerCase());
  return family ? knownAppName(family[1]) : "";
}

// Who can cover an area, by the names people know. The server's sentence carries internal names, so only «Details» shows it.
export function coverageText(requirement) {
  if (!requirement || requirement.covered === false) return "";
  const apps = (Array.isArray(requirement.by) ? requirement.by : [])
    .map((item) => (item?.kind === "mock" ? "Mock" : knownAppName(item?.id) || appNameFromModel(item?.id))).filter(Boolean);
  return apps.length ? t("ext.offices.coverage", { apps: [...new Set(apps)].join(", ") }) : "";
}

export function memberLine(member, mode = "advanced") {
  if (member?.kind === "person") return t("ext.offices.member.person", { name: member.name || t("ext.offices.member.default_person") });
  if (mode === "simple") {
    const hasWorker = typeof member?.worker === "string" && member.worker !== "" && member.worker !== "—";
    if (!hasWorker) return t("ext.offices.member.default_agent");
    const app = appNameFromModel(member.worker);
    // The worker is of the last step: once its state says something else, the line only says which app it was.
    if (member.state && member.state !== "doing") return app ? t("ext.offices.member.uses_app", { app }) : t("ext.offices.member.default_agent");
    return app ? t("ext.offices.member.worker_app", { app }) : t("ext.offices.member.working");
  }
  const worker = member?.worker && member.worker !== "—"
    ? member.worker
    : member?.agent || member?.name || t("ext.offices.member.default_agent");
  return t("ext.offices.member.worker", { model: worker });
}

export function declaredPermissionText(team) {
  const values = [...new Set((Array.isArray(team?.roles) ? team.roles : [])
    .flatMap((role) => Array.isArray(role?.permissions) ? role.permissions : []))];
  if (!values.length) return "";
  return t("ext.offices.permissions", { permissions: values.map((value) => PERMISSION_TEXT[value]?.() || value).join(", ") });
}

export function degradedAction(entry) {
  const fix = entry?.fix;
  if (!fix || typeof fix.label !== "string") return { label: "", href: null, action: null };
  const key = Object.hasOwn(FIX_TEXT, entry?.code) ? FIX_TEXT[entry.code] : null;
  return {
    label: key ? t(key) : fix.label,
    href: typeof fix.href === "string" && fix.href ? fix.href : null,
    action: typeof fix.action === "string" && fix.action ? fix.action : null,
  };
}

export function degradedMessage(code) {
  return t(DEGRADED_TEXT[code] || "ext.offices.degraded.default");
}

export function sceneTargets(offices) {
  if (!Array.isArray(offices)) return [];
  return offices.map((office) => office?.id).filter((id) => typeof id === "string" && id.length > 0);
}

// False when the office reports a fault or any area of the scene is degraded (a team waiting for its approval counts;
// OfficeServices.get only counts the packages).
export function officeWorks(office, scene) {
  if (office?.state && office.state !== "ok") return false;
  const areas = Array.isArray(scene?.areas) ? scene.areas : [];
  return !areas.some((area) => Array.isArray(area?.degraded) && area.degraded.length > 0);
}

const STEP_TEXT = Object.freeze({
  requirement_missing: "ext.offices.step.connect_app",
  installed_bundle_changed: "ext.offices.step.changed",
  bundle_not_installed: "ext.offices.step.not_installed",
  office: "ext.offices.step.office",
  review: "ext.offices.state.review",
  decision: "common.status.job.decision.label",
});

const isDegraded = (area, code) => Array.isArray(area?.degraded) && area.degraded.some((entry) => entry?.code === code);

// "Text: Menu and Shopping", or only the text when one of the areas has no name to say.
const withNames = (text, names) => names.length > 0 && names.every(Boolean)
  ? t("ext.offices.notice.named", { text, areas: joinNames(names) }) : text;

// The server gives the address with the raw id of the version; the page writes it as its own route does.
const TEAM_HREF = "#new/team/";
const teamHref = (href) => (href?.startsWith(TEAM_HREF) ? teamThreadHref(href.slice(TEAM_HREF.length)) : href);

// Every team that waits for its approval. The scene is the fresher read; an area it does not carry is read from the detail.
function teamsToApprove(areas, detail) {
  const teams = areas.filter((area) => isDegraded(area, "team_not_approved")).map((area) => ({
    areaId: area.id,
    name: displayName(area.name, area.id, ""),
    href: teamHref(degradedAction(area.degraded.find((entry) => entry?.code === "team_not_approved")).href),
  }));
  const inScene = new Set(areas.map((area) => area?.id));
  for (const area of Array.isArray(detail?.areas) ? detail.areas : []) {
    const status = area?.team?.status;
    if (!status || status === "approved" || inScene.has(area.id)) continue;
    teams.push({
      areaId: area.id,
      name: displayName(area.name, area.id, ""),
      href: area.team.version_id ? teamThreadHref(area.team.version_id) : null,
    });
  }
  return teams;
}

// What else is missing: one step for each kind, with the areas that need it.
function otherSteps(areas, scene, office) {
  const steps = new Map();
  const add = (code, action, name) => {
    const step = steps.get(code) || { code, ...action, names: [] };
    if (name !== null) step.names.push(name);
    steps.set(code, step);
  };
  for (const area of areas) {
    const name = displayName(area?.name, area?.id, "");
    for (const entry of Array.isArray(area?.degraded) ? area.degraded : []) {
      if (entry?.code !== "team_not_approved") add(String(entry?.code || ""), degradedAction(entry), name);
    }
  }
  if (!steps.size && !officeWorks({ state: scene.office?.state || office?.state }, null)) {
    add("office", { label: t("ext.offices.fix.reimport"), href: null, action: "reimport" }, null);
  }
  // What waits for the person: a result to read, or a decision with nothing to read yet.
  const waits = { review: { label: t("ext.offices.fix.open_review"), href: "#pending", action: null },
    decision: { label: t("ext.offices.fix.open_pending"), href: "#pending", action: null } };
  const wait = (place, name) => {
    if (place?.state !== "review") return;
    const code = place.job_state === "decision" ? "decision" : "review";
    add(code, waits[code], name);
  };
  for (const area of areas) wait(area, displayName(area?.name, area?.id, ""));
  wait(scene.orchestrator, currentMode() === "simple" ? t("ext.offices.the_office") : t("ext.offices.coordination"));
  return [...steps.values()].map(({ names, ...step }) => ({
    ...step, text: withNames(t(Object.hasOwn(STEP_TEXT, step.code) ? STEP_TEXT[step.code] : "ext.offices.step.other"), names),
  }));
}

const hasJob = (area) => area.state === "review" || Object.hasOwn(JOB_LABELS, area.job_state);

// A plan is «doing» until its last task ends, so it only counts while none of its areas waits for the person.
const isWorking = (scene, areas) => areas.some((area) => area?.state === "doing"
  || (Array.isArray(area?.members) && area.members.some((member) => member?.state === "doing")))
  || (scene.orchestrator?.state === "doing" && !areas.some((area) => area?.state === "review"));

const teamsLabel = (count) => (count === 1 ? t("ext.offices.status.approve_one") : t("ext.offices.status.approve_many", { count }));

// OFA-T10: the ONE state of an office and its next step. The first that applies wins: offline, loading, working, teams to
// approve, another step missing, ready. `teams` and `steps` say everything that is missing, whatever the state; `next` is
// "approve", "step", "ask" (give it a job) or "" when there is nothing to do but wait.
export function officeStatus(office, scene, detail, { offline = false } = {}) {
  const areas = Array.isArray(scene?.areas) ? scene.areas : [];
  const teams = scene ? teamsToApprove(areas, detail) : [];
  const steps = scene ? otherSteps(areas, scene, office) : [];
  const state = (kind, label, next) => ({ kind, label, next, teams, steps,
    teamsText: teams.length ? withNames(teamsLabel(teams.length), teams.map((team) => team.name)) : "" });
  if (offline) return state("offline", t("ext.offices.offline"), "");
  if (!scene) return state("loading", t("ext.offices.loading_state"), "");
  if (isWorking(scene, areas)) return state("working", t("ext.offices.status.working"), "ask");
  if (teams.length) return state("approve", teamsLabel(teams.length), "approve");
  if (steps.length) {
    return state("step", steps.length === 1 ? t("ext.offices.status.step_one") : t("ext.offices.status.step_many", { count: steps.length }), "step");
  }
  return state("ready", t("ext.offices.status.ready"), "ask");
}

export function officeRows(scene, requirements, mode = "advanced") {
  if (!scene) return [];
  const coverage = new Map((Array.isArray(requirements?.areas) ? requirements.areas : [])
    .filter((area) => typeof area?.id === "string")
    .map((area) => [area.id, area]));
  const orchestrator = scene.orchestrator || {};
  const rows = [{
    key: "coordinator",
    kind: "orchestrator",
    name: t(modeKey("ext.offices.coordination")),
    title: t(modeKey("ext.offices.coordination")),
    label: stateText(orchestrator.state || "idle", orchestrator.label),
    state: orchestrator.state || "idle",
    plan: orchestrator.plan || null,
  }];
  for (const area of Array.isArray(scene.areas) ? scene.areas : []) {
    const requirement = coverage.get(area.id);
    rows.push({
      key: "area:" + area.id,
      kind: "area",
      id: area.id,
      name: area.name || t("ext.offices.area.default"),
      title: displayName(area.name, area.id, t("ext.offices.area.default")),
      // A team that nobody approved cannot take a job, so its area is never shown as free. A job it already has is said first:
      // the notice of the office still asks for the approval.
      label: isDegraded(area, "team_not_approved") && !hasJob(area) ? t("ext.offices.area.needs_approval")
        : stateText(area.state || "idle", area.label, area.job_state),
      state: area.state || "idle",
      bundle: typeof area.bundle === "string" ? area.bundle : "",
      coverage: coverageText(requirement),
      level: levelText(area.data_class),
      requirementText: typeof requirement?.text === "string" ? requirement.text : "",
      degraded: Array.isArray(area.degraded) ? area.degraded : [],
      permissions: declaredPermissionText(area.team),
    });
    for (const member of Array.isArray(area.members) ? area.members : []) {
      rows.push({
        key: "member:" + area.id + ":" + member.id,
        kind: "member",
        areaId: area.id,
        id: typeof member.id === "string" ? member.id : "",
        name: member.name || t("ext.offices.member.default"),
        title: displayName(member.name, member.id, t("ext.offices.member.default")),
        line: memberLine(member, mode),
        label: stateText(member.state || "idle", member.label, member.job_state),
        state: member.state || "idle",
      });
    }
  }
  return rows;
}

export function createScenePoller({
  fetchScene,
  onScene,
  onFailure,
  isVisible = () => true,
  setIntervalFn = setInterval,
  clearIntervalFn = clearInterval,
}) {
  let active = false;
  let inFlight = false;
  let timer = null;

  const refresh = async () => {
    if (!active || inFlight) return;
    inFlight = true;
    let scene;
    try {
      scene = await fetchScene();
    } catch (error) {
      if (active) onFailure(error);
      return;
    } finally {
      inFlight = false;
    }
    if (active) onScene(scene);
  };

  return {
    start() {
      if (active) return Promise.resolve();
      active = true;
      timer = setIntervalFn(() => (isVisible() ? refresh() : undefined), POLL_MS);
      return refresh();
    },
    stop() {
      if (!active) return;
      active = false;
      if (timer !== null) clearIntervalFn(timer);
      timer = null;
    },
    refresh,
  };
}
