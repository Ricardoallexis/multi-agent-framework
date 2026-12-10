// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// GUI5-T31c: the ONE map of app names. Sessions use ids such as `copilot`; executors use `copilot_cli`; models use a family id such as
// `gemini`. All of them give the same name here, so the sidebar, «Apps y agentes», «Aprobaciones» and the offices never disagree.
import { t } from "./i18n.js";

export const APP_NAMES = Object.freeze({
  claude: "Claude",
  codex: "Codex",
  copilot: "Copilot",
  antigravity: "Antigravity",
  gemini: "Gemini",
  openai: "OpenAI",
  ollama: "Ollama",
});

// Other spellings of the same app: `gpt` models are OpenAI's, `agy` is the command of Antigravity.
const ALIASES = Object.freeze({ gpt: "openai", agy: "antigravity" });

// The key of the app for a session id, an executor id (`*_cli`, `*_acp`) or a model family; "" when it is not a known app.
export function appKey(id) {
  const base = String(id == null ? "" : id).trim().toLowerCase().replace(/[_-](cli|acp)$/, "");
  const key = Object.hasOwn(ALIASES, base) ? ALIASES[base] : base;
  return Object.hasOwn(APP_NAMES, key) ? key : "";
}

// The name of a known app, or "" so the caller can choose its own plain label.
export const knownAppName = (id) => { const key = appKey(id); return key ? APP_NAMES[key] : ""; };

// The name of the app, or a plain label for an id nobody knows. It never returns the raw id.
export const appName = (id) => knownAppName(id) || t("app.name.unknown");
