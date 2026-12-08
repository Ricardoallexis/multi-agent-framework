// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// SEC-T06: approving a run's tool call, its review before a function step or a held spend needs the person's click.
// The approve route answers 409 user_click_required (cause run_card_click) with a one-use approval; this module asks
// its challenge, sends the person's decision with the approvals session cookie of this browser (taken when the page
// loaded, js/auth.js) and repeats the approval with that approval_id. Every other answer is passed on unchanged.
import { ApiError, apiPost } from "./api.js";

const approvalPath = (id, action) => "/gui/api/approvals/" + encodeURIComponent(id) + "/" + action;

function clickError(cause) {
  return new ApiError({ status: 409, code: "invalid_state", details: { reason: "user_click_required", cause } });
}

function asksForClick(error) {
  const details = error && error.details;
  return Boolean(error && error.status === 409 && details && details.reason === "user_click_required"
    && details.cause === "run_card_click" && typeof details.approval_id === "string" && details.approval_id);
}

// path: the run's approve route; body: what the button sends (a tool call names its permission_request_id).
// post: injectable for tests; the browser uses apiPost.
export async function approveWithClick(path, token, body = {}, post = apiPost) {
  try {
    return await post(path, token, body);
  } catch (error) {
    if (!asksForClick(error)) throw error;
    const { approval_id: approvalId, sha256 } = error.details;
    const challenge = await post(approvalPath(approvalId, "challenge"), token, {});
    if (!challenge || typeof challenge.code !== "string" || !challenge.code) throw clickError("invalid_or_expired_code");
    // The challenge names what the server holds now; a different digest means the request changed under the person.
    if (typeof sha256 === "string" && sha256 && challenge.sha256 !== sha256) throw clickError("request_changed");
    await post(approvalPath(approvalId, "decision"), token, { code: challenge.code, decision: "approve" });
    return await post(path, token, { ...body, approval_id: approvalId });
  }
}
