// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// USO-T18: the server gives what it knows of the apps at once and may still be reading their quota («quota_renewing»). This
// asks again until the new quota is there. It never detects, probes or launches anything.
import { apiGet } from "./api.js";

export const RENEW_AGAIN_MS = 2500;
export const RENEW_TRIES = 8;

// Reads `path` and gives each answer to `onData`. Only the first reading can fail out loud. Returns the function that stops it.
export function readRenewing(path, token, onData, onError = null) {
  let on = true, timer = null, left = RENEW_TRIES;
  const read = (first) => apiGet(path, token).then(
    (data) => {
      if (!on) return;
      onData(data);
      if (data?.quota_renewing && left-- > 0) timer = setTimeout(() => { if (on) read(false); }, RENEW_AGAIN_MS);
    },
    (failure) => { if (on && first && onError) onError(failure); });
  read(true);
  return () => { on = false; if (timer) clearTimeout(timer); };
}
