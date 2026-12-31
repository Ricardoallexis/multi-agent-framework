// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// «Nuevo proyecto» (PRY-T06): an empty box where the person says what they want to achieve. A model drafts the project once and
// the card shows its stages and tasks, what could not be verified and two buttons: «Crear proyecto» (the only thing that
// creates anything, with the huella of the preview shown) and «Cambiar algo» (drafts again with the correction; no limit).
// Nothing here offers a ready-made project. Every text from the model is drawn as a text node, never as markup. The rules are
// in project-draft-model.js (pure, tested with Node); this file only holds the state and draws it.
// PRY-T12: with the `stage` prop ({projectId, revision}) the same box adds one stage to the open project: «Add this stage» is the
// only button that writes, and the project id goes only in the path of the /stages routes.
// PRY-T17: the person chooses who prepares it (js/who-prepares.js). With an app the button names it and is the permission: launch-click.js
// asks the server for the one-use click of that press, and each press is one run. The app writes nothing: it only answers with the draft.
import { html, useEffect, useRef, useState } from "../../vendor/htm-preact-standalone.module.js";
import { ApiError, apiPost } from "../../js/api.js";
import { Help, helpFor } from "../../js/help.js";
import { t } from "../../js/i18n.js";
import { launchWithClick } from "../../js/launch-click.js";
import { Wait } from "../../js/ui/wait.js";
import { APP_SLOW_MS, MODEL_CHOICE, chosen, createWhoPrepares, whoView } from "../../js/who-prepares-model.js";
import { WhoPicker, useWhoPrepares } from "../../js/who-prepares.js";
import {
  CORRECTION_MAX, CREATE_PATH, DRAFT_PATH, STAGE, TEXT_MAX,
  answerKind, askFailure, canDraft, canRedraft, cardView, cloudNotice, createBody, createFailure, draftBody, isConflict, isIdCollision, reasonLink, reasonText,
  recheckBody, recheckedAnswer, redraftLabel, say, sendLabel, sendNote, sizeNote, stagePath,
} from "./project-draft-model.js";

const whoPrepares = createWhoPrepares();         // one choice for a project and for its stages, kept for the visit

// The automatic check of a stage (PRY-T13) posts to /stages/plan: no model, nothing is written. A name of its own keeps the two
// calls that draft and create easy to count.
const planPost = apiPost;
const asApiError = (error) => (error instanceof ApiError ? error : new ApiError({ message: String(error && error.message || error) }));

export function TaskList({ tasks }) {
  return html`<ul class="project-new-tasks">${tasks.map((task, index) => html`<li key=${index}>
      <strong>${task.title}</strong>
      ${task.objective && html`<span class="project-meta"> ${task.objective}</span>`}
    </li>`)}</ul>`;
}

export function StageList({ stages }) {
  return html`<ol class="project-new-stages">${stages.map((stage) => html`<li key=${stage.number} class="project-new-stage">
    <h5><span class="project-new-number">${t("ext.project.draft.stage_number", { number: stage.number })}</span> ${stage.title}</h5>
    <${TaskList} tasks=${stage.tasks} />
  </li>`)}</ol>`;
}

export function NewProject({ token, onClose, onCreated, onStale, stage }) {
  const mode = stage ? STAGE : "";
  const [request, setRequest] = useState("");
  const [correction, setCorrection] = useState("");
  const [changing, setChanging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState(null);           // the last answer with a draft; the card shows it
  const [notice, setNotice] = useState(null);           // an answer without a draft (a reason) or null
  const [pending, setPending] = useState(null);         // a remote model waits for the person's «yes»: {answer, options}
  const [error, setError] = useState("");
  const [added, setAdded] = useState(null);             // stage mode: the title of the stage that was just added
  const [stale, setStale] = useState(false);            // stage mode: a 409 left the card as it was; adding waits for the new check
  const [rechecked, setRechecked] = useState(false);    // stage mode: the card was checked again against the changed project
  const recheck = useRef(null);                         // stage mode: after a 409, the revision the card was on; the check waits for a new one
  const [waiting, setWaiting] = useState(null);         // an app is working: {app, correct, since}
  const asking = useRef(false);                         // a second press before the next drawing asks nothing: each app run uses the person's limit
  const turn = useRef(0);                               // one more for each request and for each wait the person leaves: older answers are left out
  const [who, readWho] = useWhoPrepares(whoPrepares, token);
  const now = chosen(who);                              // whom a press would ask; null while nobody can be asked
  const picker = whoView(who);
  const box = useRef(null);
  const fix = useRef(null);
  const goBack = useRef(null);                          // the text to go back to once the wait is left
  const approval = useRef("");
  const confirmedModel = useRef("");      // the remote model the person said yes to in this box; forgotten when the box closes
  const alive = useRef(true);
  const heading = useRef(null);
  useEffect(() => () => { alive.current = false; }, []);
  useEffect(() => { if ((answer || added) && heading.current) heading.current.focus(); }, [answer, added]);
  useEffect(() => { if (!busy && goBack.current) { goBack.current.current?.focus(); goBack.current = null; } }, [busy]);
  // PRY-T13: after a 409 revision conflict the project reloads; once its new revision reaches this box the stage is checked again,
  // once, without a model and without writing. Only the person adds it. An id collision is checked immediately below.
  useEffect(() => {
    const waiting = recheck.current;
    if (!stage || !waiting || !answer || stage.revision === waiting.from) return;
    recheck.current = null;
    recheckStage(stage.revision);
  }, [stage && stage.revision]);

  async function recheckStage(revision) {
    const body = recheckBody(answer, revision);
    if (!body) return;
    setBusy(true); setError("");
    let outcome;
    try { outcome = { reply: await planPost(stagePath(stage.projectId, "plan"), token, body) }; }
    catch (failure) { outcome = { error: asApiError(failure) }; }
    if (!alive.current) return;
    const result = recheckedAnswer(answer, revision, outcome);
    if (result.kind === "failed") setError(result.message);
    else { setAnswer(result.answer); setStale(false); setRechecked(result.kind === "passed"); }
    setBusy(false);
  }

  async function ask(options) {
    if (busy || asking.current || !now) return;
    asking.current = true;
    const mine = ++turn.current, isApp = now.id !== MODEL_CHOICE;
    const isMine = () => alive.current && mine === turn.current;
    setBusy(true); setError(""); setNotice(null); setPending(null);
    if (isApp) setWaiting({ app: now.name, correct: Boolean(options.previous), since: Date.now() });
    try {
      const model = confirmedModel.current;
      const draftPath = stage ? stagePath(stage.projectId, "draft") : DRAFT_PATH;
      const body = draftBody(request, {
        ...options, who: now, approvalId: approval.current, ...(model ? { confirmCloud: true, cloudModel: model } : {}),
        ...(stage ? { expectedRevision: stage.revision } : {}),
      });
      const reply = isApp ? { ...await launchWithClick(draftPath, token, body), executor_id: now.id } : await apiPost(draftPath, token, body);
      if (!isMine()) return;
      const kind = answerKind(reply, mode);
      if (kind === "draft") { setAnswer(reply); setChanging(false); setCorrection(""); approval.current = ""; recheck.current = null; setStale(false); setRechecked(false); }
      else if (kind === "cloud_confirmation_required") { confirmedModel.current = ""; setPending({ answer: reply, options }); }
      else {
        if (kind === "secret_review_required" && reply.approval_id) approval.current = reply.approval_id;
        setNotice(reply);
      }
    } catch (failure) {
      if (isMine()) setError(askFailure(asApiError(failure), now));
    } finally {
      if (isMine()) { asking.current = false; setBusy(false); setWaiting(null); }
    }
  }

  // Choosing sends nothing. A question about a remote model that was open falls: it was about another choice.
  function choose(id) {
    if (id !== who.choice) setPending(null);
    whoPrepares.choose(id);
  }

  // The person goes on without this answer; if it still arrives, it is left out.
  function stopWaiting() {
    turn.current += 1;
    asking.current = false;
    goBack.current = waiting.correct ? fix : box;
    setBusy(false); setWaiting(null);
  }

  async function create() {
    const body = createBody(answer, mode);
    if (!body || busy) return;
    setBusy(true); setError("");
    try {
      const createPath = stage ? stagePath(stage.projectId, "create") : CREATE_PATH;
      const made = await apiPost(createPath, token, body);
      if (!alive.current) return;
      if (stage) { setAdded(answer.draft.title); setAnswer(null); setBusy(false); }
      if (onCreated) onCreated(made.id);
    } catch (failure) {
      const problem = asApiError(failure);
      if (!alive.current) return;
      setError(createFailure(problem, mode)); setBusy(false);
      if (stage && isConflict(problem)) {                                        // nothing was added: the card stays and is checked again
        setStale(true); setRechecked(false);
        if (isIdCollision(problem)) {
          recheck.current = null;
          if (onStale) onStale();
          await recheckStage(stage.revision);
        } else {
          recheck.current = { from: stage.revision };
          if (onStale) onStale();
        }
      }
    }
  }

  const card = answer ? cardView(answer, mode) : null;
  const view = card && stale ? { ...card, canCreate: false } : card;          // a 409 keeps the card; adding waits for the new check
  const cloud = pending ? cloudNotice(pending.answer, mode) : null;
  const link = notice ? reasonLink(notice, mode) : null;
  const note = picker.hint || sendNote(mode, now), size = sizeNote(mode, now), fixNote = picker.hint || sendNote(mode, now, true);
  const pickerHelp = {
    who: helpFor("project.draft_who"), whoMark: html`<${Help} topic="project.draft_who" compact=${true} />`,
    model: helpFor("project.draft_model"), modelMark: html`<${Help} topic="project.draft_model" compact=${true} />`,
  };
  const wait = waiting && html`<div class="offices-create-wait">
    <${Wait} label=${t(waiting.correct ? "ext.offices.create.wait.app_correct" : "ext.offices.create.wait.app_draft", { app: waiting.app })}
      detail=${t("ext.offices.create.wait.app_detail")} hint=${t("ext.project.draft.wait_hint", { app: waiting.app })} slowAfterMs=${APP_SLOW_MS} since=${waiting.since} />
    <div class="project-new-actions">
      <button type="button" class="btn secondary" ...${helpFor("project.draft_wait")} onClick=${stopWaiting}>${t("ext.offices.create.stop")}</button>
      <${Help} topic="project.draft_wait" compact=${true} />
    </div>
  </div>`;
  return html`<section class="project-new" aria-label=${say(mode, "title")}>
    <div class="project-new-head">
      <h3>${say(mode, "title")}</h3>
      ${stage ? html`<button type="button" class="btn secondary" onClick=${() => onClose && onClose()} ...${helpFor("project.stage_back")}>${say(mode, "back")}</button>
      <${Help} topic="project.stage_back" compact=${true} />` : html`<button type="button" class="btn secondary" onClick=${() => onClose && onClose()} ...${helpFor("project.draft_back")}>${say(mode, "back")}</button>
      <${Help} topic="project.draft_back" compact=${true} />`}
    </div>
    ${added !== null && html`<section class="project-new-card" role="status" aria-label=${t("ext.project.stage.added_title")}>
      <h4 tabIndex="-1" ref=${heading}>${t("ext.project.stage.added_title")}</h4>
      <p>${t("ext.project.stage.added", { title: added })}</p>
    </section>`}
    ${added === null && html`<p class="project-meta">${say(mode, "intro")}</p>`}
    ${added === null && html`<form class="project-new-form" onSubmit=${(event) => { event.preventDefault(); if (!busy && canDraft(request)) { setAnswer(null); setStale(false); setRechecked(false); ask({}); } }}>
      <label for="project-new-text">${say(mode, "text_label")}</label>
      <textarea id="project-new-text" ref=${box} maxLength=${TEXT_MAX} value=${request} disabled=${busy} ...${helpFor("project.draft_text")}
        onInput=${(event) => setRequest(event.target.value)}></textarea>
      <${Help} topic="project.draft_text" />
      <${WhoPicker} who=${picker} id="project-new" scope="draft" disabled=${busy} help=${pickerHelp} onRetry=${readWho}
        onChoose=${choose} onModel=${whoPrepares.chooseModel} onEffort=${whoPrepares.chooseEffort} />
      ${note && html`<p class="project-meta">${note}</p>`}
      ${size && html`<p class="project-meta">${size}</p>`}
      <div class="project-new-actions">
        ${stage ? html`<button type="submit" class="btn" disabled=${busy || !now || !canDraft(request)} ...${helpFor("project.stage_send")}>
          ${busy && !answer ? t("ext.project.draft.drafting") : sendLabel(mode, now)}</button>
        <${Help} topic="project.stage_send" compact=${true} />` : html`<button type="submit" class="btn" disabled=${busy || !now || !canDraft(request)} ...${helpFor("project.draft_send")}>
          ${busy && !answer ? t("ext.project.draft.drafting") : sendLabel(mode, now)}</button>
        <${Help} topic="project.draft_send" compact=${true} />`}
      </div>
      ${wait && !waiting.correct && wait}
    </form>`}

    ${cloud && html`<div class="project-new-notice" role="group" aria-label=${t("ext.project.draft.cloud_title")}>
      <p>${cloud.text}</p>
      ${cloud.contextText && html`<p>${cloud.contextText}</p>`}
      ${cloud.privateText && html`<p>${cloud.privateText}</p>`}
      ${cloud.localText && html`<p>${cloud.localText} <a href="#apps">${t("ext.project.draft.apps_link")}</a></p>`}
      <div class="project-new-actions">
        <button type="button" class="btn" disabled=${busy} ...${helpFor("project.draft_cloud")}
          onClick=${() => { confirmedModel.current = cloud.model; ask(pending.options); }}>${cloud.sendLabel}</button>
        <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("project.draft_cloud")}
          onClick=${() => setPending(null)}>${t("ext.project.draft.cancel")}</button>
        <${Help} topic="project.draft_cloud" compact=${true} />
      </div>
    </div>`}

    ${notice && html`<p class="project-new-notice" role="status">${reasonText(notice, mode)}${link ? html` <a href=${link.href}>${link.label}</a>` : null}</p>`}
    ${error && html`<p class="project-error" role="alert">${error}</p>`}
    ${rechecked && !error && view && view.canCreate && html`<p class="project-new-notice" role="status">${t("ext.project.stage.rechecked")}</p>`}

    ${view && html`<section class="project-new-card" role="group" aria-label=${say(mode, "card_title")}>
      <h4 tabIndex="-1" ref=${heading}>${view.title}</h4>
      <p class="project-meta">${view.countsText} · ${view.modelText}</p>
      ${stage ? html`<${TaskList} tasks=${view.tasks} />` : html`<${StageList} stages=${view.stages} />`}
      ${view.problems.length > 0 && html`<div class="project-new-problems" role="alert">
        <strong>${t("ext.project.draft.problems")}</strong>
        <ul>${view.problems.map((problem, index) => html`<li key=${index}>${problem}</li>`)}</ul>
      </div>`}
      <p class="project-meta">${stage ? view.unauthorizedText : t("ext.project.draft.private_note")}</p>
      ${view.noExecutor && html`<p class="project-meta">${say(mode, "no_executor")} <a href="#apps">${t("ext.project.draft.apps_link")}</a></p>`}
      <p class="project-meta">${say(mode, "not_created")}</p>
      ${changing && html`<div class="project-new-change">
        <label for="project-new-correction">${t("ext.project.draft.change_label")}</label>
        <textarea id="project-new-correction" ref=${fix} maxLength=${CORRECTION_MAX} value=${correction} disabled=${busy}
          ...${helpFor("project.draft_change")} onInput=${(event) => setCorrection(event.target.value)}></textarea>
        <div class="project-new-actions">
          <button type="button" class="btn" disabled=${busy || !now || !canRedraft(correction)} ...${helpFor("project.draft_redraft")}
            onClick=${() => ask({ previous: answer.draft, correction })}>${busy ? t("ext.project.draft.drafting") : redraftLabel(now)}</button>
          <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("project.draft_redraft")}
            onClick=${() => { setChanging(false); setCorrection(""); }}>${t("ext.project.draft.cancel")}</button>
          <${Help} topic="project.draft_redraft" compact=${true} />
        </div>
        ${fixNote && html`<p class="project-meta">${fixNote}</p>`}
        ${wait && waiting.correct && wait}
      </div>`}
      <div class="project-new-actions">
        ${stage ? html`<button type="button" class="btn" disabled=${busy || !view.canCreate} ...${helpFor("project.stage_create")}
          onClick=${create}>${say(mode, "create")}</button>` : html`<button type="button" class="btn" disabled=${busy || !view.canCreate} ...${helpFor("project.draft_create")}
          onClick=${create}>${say(mode, "create")}</button>`}
        <button type="button" class="btn secondary" disabled=${busy || changing} ...${helpFor("project.draft_change")}
          onClick=${() => setChanging(true)}>${t("ext.project.draft.change")}</button>
        ${stage ? html`<${Help} topic="project.stage_create" compact=${true} />` : html`<${Help} topic="project.draft_create" compact=${true} />`}<${Help} topic="project.draft_change" compact=${true} />
      </div>
    </section>`}
  </section>`;
}
