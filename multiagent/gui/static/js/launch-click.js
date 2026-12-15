// Copyright 2026 contributors
// SPDX-License-Identifier: Apache-2.0
// The send or review button begins one challenge and retries only its original body.
import { ApiError, apiPost } from "./api.js";

const approvalPath = (id, action) => "/gui/api/approvals/" + encodeURIComponent(id) + "/" + action;

function clickError(cause) {
  return new ApiError({ status: 409, code: "invalid_state", details: { reason: "user_click_required", cause } });
}

// A failure before the retry (no session, a refused or expired challenge, the network) is a failure of the click:
// the chat keeps what the person wrote. Its own code and cause still choose the text.
function clickFailure(failure) {
  const details = (failure && failure.details) || {};
  if (details.reason === "user_click_required") return failure;
  return new ApiError({ status: (failure && failure.status) || 0, code: (failure && failure.code) || "network_error",
    message: (failure && failure.message) || "", details: { ...details, reason: "user_click_required", cause: "click_failed" } });
}

function asksForClick(error) {
  const details = error && error.details;
  return Boolean(error && error.status === 409 && details && details.reason === "user_click_required"
    && details.cause === "executor_launch_click" && typeof details.approval_id === "string" && details.approval_id);
}

export async function launchWithClick(path, token, body, post = apiPost) {
  // Snapshot the request once. A rerender while the challenge is open cannot change the retry.
  const request = { ...body };
  try {
    return await post(path, token, request);
  } catch (error) {
    if (!asksForClick(error)) throw error;
    const { approval_id: approvalId, sha256 } = error.details;
    try {
      const challenge = await post(approvalPath(approvalId, "challenge"), token, {});
      if (!challenge || typeof challenge.code !== "string" || !challenge.code) throw clickError("invalid_or_expired_code");
      if (challenge.sha256 !== sha256) throw clickError("request_changed");
      await post(approvalPath(approvalId, "decision"), token, { code: challenge.code, decision: "approve" });
    } catch (failure) {
      throw clickFailure(failure);
    }
    return await post(path, token, { ...request, approval_id: approvalId });
  }
}
