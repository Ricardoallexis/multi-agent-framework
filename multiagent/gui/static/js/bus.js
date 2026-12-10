// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Fan-out of the single SSE stream: the shell publishes each event once, views subscribe.
const listeners = new Set();

// GUI5-T39c: what new-session.js says when it launches an app (at the click, when the launch's task is first read and when
// it ends), so the history on the left reads again at once. Body: { type, task_id }.
export const EXECUTOR_LAUNCH_EVENT = "gui.executor_launch";

function deliver(body) {
  if (!body || typeof body !== "object") return;
  for (const listener of [...listeners]) {
    try { listener(body); } catch (_) { /* one broken view must not silence the others */ }
  }
}

// event is what stream.js gives: { id, type, data } where data is the JSON of the run event.
export function publishEvent(event) {
  let body = null;
  try { body = JSON.parse(event.data); } catch (_) { return; }
  deliver(body);
}

// GUI5-T39c: a change the page itself made reaches the same listeners, without the stream; body is a plain object.
export function publishLocal(body) {
  deliver(body);
}

export function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

// Runs fn at most once per wait window after the last call; cancel() drops a pending call.
export function debounce(fn, wait) {
  let timer = 0;
  const run = (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => { timer = 0; fn(...args); }, wait);
  };
  run.cancel = () => { clearTimeout(timer); timer = 0; };
  return run;
}
