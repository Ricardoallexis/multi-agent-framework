// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// APP-T01: the page's side of the app window's bridge (pywebview's js_api). In the window the address has no token;
// the page asks the window once for its start-up token and approvals code. A browser tab never waits for a bridge.

// How long a page in the window waits for pywebview to hand over its bridge before it goes on without it.
export const BRIDGE_WAIT_MS = 10000;

function bridgeApi(scope) {
  const api = scope?.pywebview?.api;
  return api && typeof api.consume_bootstrap === "function" ? api : null;
}

// True inside the app window: pywebview's bridge is there, or the page runs in Edge WebView2.
export function inAppWindow(scope = globalThis) {
  return Boolean(scope?.pywebview?.api || scope?.chrome?.webview);
}

// The bridge once pywebview says it is ready ("pywebviewready"), or null after waitMs.
export function whenBridgeReady(scope = globalThis, waitMs = BRIDGE_WAIT_MS) {
  const ready = bridgeApi(scope);
  if (ready) return Promise.resolve(ready);
  if (typeof scope?.addEventListener !== "function") return Promise.resolve(null);
  return new Promise(resolve => {
    let timer = null;
    const done = () => {
      scope.removeEventListener("pywebviewready", done);
      clearTimeout(timer);
      resolve(bridgeApi(scope));
    };
    scope.addEventListener("pywebviewready", done);
    timer = setTimeout(done, waitMs);
  });
}

// { token, approval } from the window, once; null in a browser tab, without a bridge, or for an answer without a token.
export async function takeWindowBootstrap(scope = globalThis, waitMs = BRIDGE_WAIT_MS) {
  if (!inAppWindow(scope)) return null;
  const api = await whenBridgeReady(scope, waitMs);
  if (!api) return null;
  let answer = null;
  try { answer = await api.consume_bootstrap(); } catch (_) { return null; }
  if (!answer || typeof answer.token !== "string" || !answer.token) return null;
  return { token: answer.token, approval: typeof answer.approval === "string" ? answer.approval : "" };
}
