// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Pure presentation data for the segmented work progress view.

const TONES = { done: "success", review: "warning", doing: "info", ready: "neutral",
  todo: "neutral", blocked: "danger", unauthorized: "attention" };
const APPS = { gemini: "Gemini", openai: "OpenAI", ollama: "Ollama",
  claude_cli: "Claude", codex_cli: "Codex", copilot_cli: "Copilot",
  antigravity_cli: "Antigravity (agy)" };

export function pieces(data) {
  return (Array.isArray(data?.segments) ? data.segments : []).map((item) => {
    const state = item.unauthorized ? "unauthorized" : item.key;
    return { id: item.task_id, title: item.title, state, tone: TONES[state] || "neutral" };
  });
}

export function nowLines(data, simple) {
  return (Array.isArray(data?.now) ? data.now : []).map((item) => ({
    taskId: item.task_id, title: item.title, app: APPS[item.app] || null,
    model: simple ? null : item.model || null, since: item.since || null,
  }));
}

export function forYouLines(data) {
  const source = data?.for_you || {};
  return Object.fromEntries(["reviews", "approvals", "waiting", "blocked"]
    .map((kind) => [kind, Array.isArray(source[kind]) ? source[kind] : []]));
}

export function sameAs(prev, next) {
  return Boolean(prev && next && prev.segmented === next.segmented &&
    prev.last_change?.seq != null && prev.last_change.seq === next.last_change?.seq);
}
