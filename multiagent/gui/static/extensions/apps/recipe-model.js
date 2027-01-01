// Copyright 2026 contributors
// SPDX-License-Identifier: Apache-2.0
// Pure form and review helpers for CLI recipes.
import "./i18n.js";
import { t } from "../../js/i18n.js";
import { singleWayBox } from "./agent-box-model.js";

export const PATH = "/gui/api/cli-recipes";
export const recipePath = (id, action = "") => PATH + "/" + encodeURIComponent(id) + (action ? "/" + action : "");
export const lines = (text) => String(text || "").split(/\r?\n/).map((part) => part.trim()).filter(Boolean);
export const emptyForm = () => ({
  name: "", argv: "run\n--model\n{model}", models: "", efforts: "", prompt: "stdin",
  read: "", write: "", success: '{"exit_codes":[0]}', output: '{"format":"text"}', usage: "",
});
export const fromRecipe = (row) => ({
  name: row.name || "",
  argv: (row.argv || []).map((item) => typeof item === "string" ? item : JSON.stringify(item)).join("\n"),
  models: (row.models?.values || []).join("\n"),
  efforts: (row.efforts?.values || []).join("\n"),
  prompt: row.prompt || "stdin",
  read: (row.permission_args?.read || []).join("\n"),
  write: (row.permission_args?.write || []).join("\n"),
  success: JSON.stringify(row.success || { exit_codes: [0] }),
  output: JSON.stringify(row.output || { format: "text" }),
  usage: row.usage ? JSON.stringify(row.usage) : "",
});
export function saveBody(form, observedAt = new Date().toISOString()) {
  const argv = lines(form.argv).map((item) => item.startsWith("{") && item.includes('"if"') ? JSON.parse(item) : item);
  const evidence = (values, provenance, source) => ({
    values: lines(values), provenance, source, scope: "cli", observed_at: observedAt,
  });
  const result = {
    name: form.name.trim(), argv, prompt: form.prompt,
    permission_args: { read: lines(form.read), write: lines(form.write) },
    success: JSON.parse(form.success || '{"exit_codes":[0]}'),
    output: JSON.parse(form.output || '{"format":"text"}'),
  };
  if (form.usage?.trim()) result.usage = JSON.parse(form.usage);
  if (argv.some((item) => JSON.stringify(item).includes("{model}"))) {
    result.models = evidence(form.models, "person_declared", "person");
  }
  if (argv.some((item) => JSON.stringify(item).includes("{effort}"))) {
    result.efforts = evidence(form.efforts, "cli_help", "help");
  }
  return result;
}
// A budget that stops the draft says the same as in every other place with no run behind the call (USO-T22).
const SHARED_REASONS = ["budget_cut", "budget_unknown_cost"];
export const reasonText = (reason) => t((SHARED_REASONS.includes(reason) ? "common.error." : "ext.apps.recipe.reason.") + reason);
export const reviews = (row) => (row.flag_reviews || []).map((item) => ({
  ...item, warning: item.may_skip_confirmations ? t("ext.apps.recipe.review_warning") : "",
}));
export const stateText = (row) => t("ext.apps.recipe.state." + (row.state || "disabled"));
export function recipeBox(row) {
  const state = row.state === "active" ? "active" : row.state === "paused" ? "paused" : "disabled";
  const tone = state === "active" ? "success" : state === "paused" ? "warning" : "neutral";
  const shape = state === "active" ? "disc" : state === "paused" ? "diamond" : "ring";
  return singleWayBox({ id: row.id, name: row.name, kind: "tasks", state,
    chip: { text: stateText(row), tone, shape, explanation: stateText(row) }, asks: state !== "active" });
}
export function proposedEfforts(help, argv) {
  try {
    const items = lines(argv).map((item) => item.startsWith("{") ? JSON.parse(item) : item);
    const group = items.find((item) => item && typeof item === "object" && item.if === "effort");
    const args = group?.args || [];
    const index = args.findIndex((item) => item === "{effort}" || String(item).endsWith("={effort}"));
    const flag = index < 0 ? null : (String(args[index]).includes("=") ? String(args[index]).split("=")[0] : args[index - 1]);
    return help?.levels_by_flag?.[flag] || [];
  } catch (_) {
    return [];
  }
}
