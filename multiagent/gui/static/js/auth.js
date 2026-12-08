// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Local token handling: read it from the URL fragment once (browser tab) or from the app window's bridge once
// (APP-T01), and keep it in sessionStorage.
import { takeWindowBootstrap } from "./desktop-bridge.js";
import { t } from "./i18n.js";
const KEY = "multiagent.gui.token";
let approvalSessionError = "";
let windowToken = "";   // the token the window's bridge gave, for when sessionStorage is blocked

export function getApprovalSessionError() { return approvalSessionError; }

function reportApprovalSessionError(message) {
  approvalSessionError = message;
  window.dispatchEvent(new CustomEvent("approval-session-error", { detail: message }));
}

// Exchange the one-time approvals code of this start for the approvals session cookie (SEC-T06).
function startApprovalSession(token, approval) {
  if (!approval) return;
  fetch("/gui/api/approvals/session", {
    method: "POST", headers: { ...authHeaders(token), "Content-Type": "application/json" },
    body: JSON.stringify({ code: approval }), credentials: "same-origin", cache: "no-store",
  }).then(async response => {
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      reportApprovalSessionError(detail?.detail?.message || t("shell.restart_for_approvals"));
    }
  }).catch(() => reportApprovalSessionError(t("shell.approval_session_failed")));
}

function storedToken() {
  try { return sessionStorage.getItem(KEY) || ""; } catch (_) { return ""; }
}

function keepToken(token) {
  try { sessionStorage.setItem(KEY, token); } catch (_) { /* storage blocked */ }
}

export function loadToken() {
  const fragment = new URLSearchParams(location.hash.replace(/^#/, ""));
  const match = fragment.get("token");
  if (match) {
    keepToken(match);
    // Drop the fragment so the token is not left in the address bar or history.
    history.replaceState(null, "", location.pathname + location.search);
    startApprovalSession(match, fragment.get("approval"));
    return match;
  }
  return storedToken() || windowToken;
}

export function clearToken() {
  windowToken = "";
  try { sessionStorage.removeItem(KEY); } catch (_) { /* ignore */ }
}

export function authHeaders(token) {
  return { Authorization: "Bearer " + token, Accept: "application/json" };
}

// signal (optional): an AbortSignal that cancels the request (main.js uses it to bound the wait for the extension list).
export async function getJSON(path, token, signal) {
  const response = await fetch(path, { headers: authHeaders(token), cache: "no-store", signal });
  if (!response.ok) throw Object.assign(new Error("HTTP " + response.status), { status: response.status });
  return response.json();
}

// In the app window the address carries no token: take it (and the approvals code) once from the window's bridge
// before the page asks for it. A browser tab, a start link or a token already kept never asks the bridge.
async function adoptWindowToken() {
  if (typeof location === "undefined") return;
  if (new URLSearchParams(location.hash.replace(/^#/, "")).get("token") || storedToken()) return;
  const bootstrap = await takeWindowBootstrap();
  if (!bootstrap) return;
  windowToken = bootstrap.token;
  keepToken(bootstrap.token);
  // On a later turn: auth.js and i18n.js share an import cycle, so a page that enters it at i18n.js runs i18n.js only
  // after this module, and a failed exchange reports through t().
  setTimeout(() => startApprovalSession(bootstrap.token, bootstrap.approval), 0);
}

await adoptWindowToken().catch(() => {});
