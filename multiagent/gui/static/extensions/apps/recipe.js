// Copyright 2026 contributors
// SPDX-License-Identifier: Apache-2.0
// Every program launch here follows an explicit button press. Server text is rendered as text.
import "./i18n.js";
import { html, useEffect, useState } from "../../vendor/htm-preact-standalone.module.js";
import { apiGet, apiPost, apiPut } from "../../js/api.js";
import { Help, helpFor } from "../../js/help.js";
import { t } from "../../js/i18n.js";
import { activateExecutor, deactivateExecutor, requestActivation } from "./activation.js";
import { AgentBox } from "./agent-box.js";
import { PATH, recipePath, fromRecipe, saveBody, reasonText, reviews, recipeBox, proposedEfforts } from "./recipe-model.js";

const post = (token) => (path, body) => apiPost(path, token, body);

function RecipeCard({ row, mode, token, refresh }) {
  const [form, setForm] = useState(() => fromRecipe(row));
  const [help, setHelp] = useState(null);
  const [draft, setDraft] = useState(null);
  const [saved, setSaved] = useState(null);
  const [note, setNote] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [cloud, setCloud] = useState(false);
  const [cloudModel, setCloudModel] = useState(null);
  const [cloudNeeded, setCloudNeeded] = useState(false);
  const [correction, setCorrection] = useState("");
  const [approvalId, setApprovalId] = useState(null);
  const field = (name) => (event) => setForm((value) => ({ ...value, [name]: event.target.value }));
  const action = async (name, call) => {
    setBusy(name); setError("");
    try { await call(); refresh(); }
    catch (failure) { setError(failure?.details?.reason ? reasonText(failure.details.reason) : failure.message); }
    finally { setBusy(""); }
  };
  const path = (suffix) => recipePath(row.id, suffix);
  const scope = row.id;
  const content = html`<div class="apps-agent-card apps-recipe-content">
    ${mode !== "simple" && html`
    ${row.reason && html`<p>${reasonText(row.reason)}</p>`}
    ${row.changes?.map((change) => html`<p key=${change.field}>${t("ext.apps.recipe.change")}: ${change.field}</p>`)}
    <p>${row.program || t("ext.apps.recipe.no_program")}</p>
    <button type="button" class="btn secondary" disabled=${!!busy} ...${helpFor("apps.recipe_program", { scope })} onClick=${() => action("pick", async () => {
      await apiPost(path("program/pick"), token, {}); setHelp(null);
    })}>${t("ext.apps.recipe.pick")}</button>
    <${Help} topic="apps.recipe_program" compact=${true} scope=${scope} />
    <p>${t("ext.apps.recipe.help_note")}</p>
    <button type="button" class="btn secondary" disabled=${!!busy || !row.program} ...${helpFor("apps.recipe_help", { scope })} onClick=${() => action("help", async () => {
      const result = await apiPost(path("help"), token, { args: "--help" });
      setHelp(result);
      setForm((value) => ({ ...value, efforts: value.efforts || proposedEfforts(result, value.argv).join("\n") }));
    })}>${t("ext.apps.recipe.help")}</button>
    <button type="button" class="btn secondary" disabled=${!!busy || !row.program} ...${helpFor("apps.recipe_help", { scope })} onClick=${() => action("check", async () => {
      const result = await apiPost(path("check"), token, {});
      setHelp(result);
      setForm((value) => ({ ...value, efforts: value.efforts || proposedEfforts(result, value.argv).join("\n") }));
    })}>${t("ext.apps.recipe.check")}</button>
    <${Help} topic="apps.recipe_help" compact=${true} scope=${scope} />
    ${help && html`<p>${t("ext.apps.recipe.help_read", { bytes: help.bytes })}: ${help.flags.join(", ")}</p>`}
    ${help && proposedEfforts(help, form.argv).length > 0 && html`<p>${t("ext.apps.recipe.efforts_found")}: ${proposedEfforts(help, form.argv).join(", ")}</p>`}
    <button type="button" class="btn secondary" disabled=${!!busy || !help} ...${helpFor("apps.recipe_draft", { scope })} onClick=${() => action("draft", async () => {
      const result = await apiPost(path("draft"), token,
        { previous: draft, correction, confirm_cloud: cloud, cloud_model: cloud ? cloudModel : null,
          approval_id: approvalId });
      if (result.reason === "cloud_confirmation_required") {
        setCloudNeeded(true); setCloud(false); setCloudModel(result.model); setError(reasonText(result.reason)); return;
      }
      if (result.reason === "secret_review_required") {
        setApprovalId(result.approval_id); setError(reasonText(result.reason)); return;
      }
      if (result.reason) { setError(reasonText(result.reason)); return; }
      setDraft(result.draft);
      setForm((value) => ({ ...value, argv: result.draft.argv.map((item) => typeof item === "string" ? item : JSON.stringify(item)).join("\n"),
        prompt: result.draft.prompt, read: result.draft.permission_args.read.join("\n"),
        write: result.draft.permission_args.write.join("\n"),
        success: JSON.stringify(result.draft.success || { exit_codes: [0] }),
        output: JSON.stringify(result.draft.output || { format: "text" }),
        usage: result.draft.usage ? JSON.stringify(result.draft.usage) : "" }));
    })}>${t("ext.apps.recipe.draft")}</button>
    <${Help} topic="apps.recipe_draft" compact=${true} scope=${scope} />
    ${cloudNeeded && html`<label><input type="checkbox" ...${helpFor("apps.recipe_draft", { scope })} checked=${cloud} onChange=${(event) => setCloud(event.target.checked)} />${t("ext.apps.recipe.cloud_confirm", { model: cloudModel })}</label>`}
    <label>${t("ext.apps.recipe.correction")}<input ...${helpFor("apps.recipe_draft", { scope })} value=${correction} onInput=${(event) => setCorrection(event.target.value)} /></label>
    <label>${t("ext.apps.recipe.name")}<input ...${helpFor("apps.recipe_fields", { scope })} value=${form.name} onInput=${field("name")} /></label>
    <${Help} topic="apps.recipe_fields" compact=${true} scope=${scope} />
    <label>${t("ext.apps.recipe.argv")}<textarea rows="5" ...${helpFor("apps.recipe_fields", { scope })} value=${form.argv} onInput=${field("argv")}></textarea></label>
    <label>${t("ext.apps.recipe.models")}<textarea rows="2" ...${helpFor("apps.recipe_fields", { scope })} value=${form.models} onInput=${field("models")}></textarea></label>
    <label>${t("ext.apps.recipe.efforts")}<textarea rows="2" ...${helpFor("apps.recipe_fields", { scope })} value=${form.efforts} onInput=${field("efforts")}></textarea></label>
    <label>${t("ext.apps.recipe.prompt")}<select ...${helpFor("apps.recipe_fields", { scope })} value=${form.prompt} onChange=${field("prompt")}>
      <option value="stdin">stdin</option><option value="file">file</option></select></label>
    <label>${t("ext.apps.recipe.read")}<textarea rows="2" ...${helpFor("apps.recipe_fields", { scope })} value=${form.read} onInput=${field("read")}></textarea></label>
    <label>${t("ext.apps.recipe.write")}<textarea rows="2" ...${helpFor("apps.recipe_fields", { scope })} value=${form.write} onInput=${field("write")}></textarea></label>
    <label>${t("ext.apps.recipe.success")}<input ...${helpFor("apps.recipe_fields", { scope })} value=${form.success} onInput=${field("success")} /></label>
    <label>${t("ext.apps.recipe.output")}<input ...${helpFor("apps.recipe_fields", { scope })} value=${form.output} onInput=${field("output")} /></label>
    <label>${t("ext.apps.recipe.usage")}<input ...${helpFor("apps.recipe_fields", { scope })} value=${form.usage} onInput=${field("usage")} /></label>
    <button type="button" class="btn secondary" disabled=${!!busy || !help} ...${helpFor("apps.recipe_save", { scope })} onClick=${() => action("save", async () => {
      setSaved(await apiPut(path(), token, saveBody(form)));
    })}>${t("ext.apps.recipe.save")}</button>
    <${Help} topic="apps.recipe_save" compact=${true} scope=${scope} />
    ${saved && reviews(saved).map((item) => html`<p key=${item.flag}>${item.flag}: ${item.help_line} ${item.warning}</p>`)}`}
    ${mode === "simple" && !row.valid && html`<p class="apps-notice" role="status">${t("ext.apps.recipe.finish_in_advanced")}</p>`}
    ${row.valid && row.state !== "active" && html`<button type="button" class="btn" disabled=${!!busy} ...${helpFor("apps.recipe_activate", { scope })} onClick=${() => action("request", async () => {
      const result = await requestActivation({ executorId: row.id, post: post(token) });
      if (result.ok) setNote(result.request); else setError(result.message);
    })}>${t("ext.apps.recipe.activate")}</button>
      <${Help} topic="apps.recipe_activate" compact=${true} scope=${scope} />`}
    ${note && html`<div><p>${note.note}</p><button type="button" class="btn" disabled=${!!busy} ...${helpFor("apps.recipe_activate", { scope })} onClick=${() => action("activate", async () => {
      const result = await activateExecutor({ token, executorId: row.id, post: post(token), request: note });
      if (!result.ok) throw Error(result.message);
      setNote(null);
    })}>${t("ext.apps.recipe.confirm_activate")}</button></div>`}
    ${row.state === "active" && html`<button type="button" class="btn secondary" disabled=${!!busy} ...${helpFor("apps.recipe_activate", { scope })} onClick=${() => action("deactivate", async () => {
      await deactivateExecutor({ token, executorId: row.id, post: post(token) });
    })}>${t("ext.apps.recipe.deactivate")}</button>
      <${Help} topic="apps.recipe_activate" compact=${true} scope=${scope} />`}
    ${mode !== "simple" && html`<button type="button" class="btn secondary" disabled=${!!busy} ...${helpFor("apps.recipe_remove", { scope })} onClick=${() => {
      if (window.confirm(t("ext.apps.recipe.remove_confirm"))) action("remove", () => apiPost(path("remove"), token, {}));
    }}>${t("ext.apps.recipe.remove")}</button>
    <${Help} topic="apps.recipe_remove" compact=${true} scope=${scope} />`}
    ${error && html`<p role="alert" class="message error">${error}</p>`}
  </div>`;
  const box = recipeBox(row);
  const wayRows = new Map([[row.id, { step: () => content }]]);
  return html`<${AgentBox} box=${box} mode=${mode} models=${[]} defaults="" rows=${wayRows}
    startOpen=${false} tech=${false} setTech=${() => {}} onService=${() => {}} />`;
}

export function RecipeSection({ mode, token }) {
  const [name, setName] = useState("");
  const [rows, setRows] = useState([]);
  const [round, setRound] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    apiGet(PATH, token).then((value) => { if (live) setRows(value.recipes || []); },
      (failure) => { if (live) setError(failure.message); });
    return () => { live = false; };
  }, [mode, token, round]);
  if (mode === "simple" && rows.length === 0 && !error) return null;
  const refresh = () => setRound((value) => value + 1);
  return html`<section class="apps-agent-section" aria-label=${t("ext.apps.recipe.title")}>
    ${mode !== "simple" && html`<h3>${t("ext.apps.recipe.title")}</h3>
    <p>${t("ext.apps.recipe.intro")}</p>
    <label>${t("ext.apps.recipe.name")}<input ...${helpFor("apps.recipe_add", { scope: "section" })} value=${name} onInput=${(event) => setName(event.target.value)} /></label>
    <button type="button" class="btn" disabled=${!name.trim()} ...${helpFor("apps.recipe_add", { scope: "section" })} onClick=${async () => {
      try { await apiPost(PATH, token, { name: name.trim() }); setName(""); refresh(); }
      catch (failure) { setError(failure.message); }
    }}>${t("ext.apps.recipe.add")}</button>
    <${Help} topic="apps.recipe_add" compact=${true} scope="section" />`}
    <ul class="apps-boxes">${rows.map((row) => html`<${RecipeCard} key=${row.id} row=${row} mode=${mode} token=${token} refresh=${refresh} />`)}</ul>
    ${error && html`<p role="alert" class="message error">${error}</p>`}
  </section>`;
}
