// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// UX-T34: what a person wrote in a chat and has not sent waits here while they look at another section. It lives in the memory of
// this page only: it is never saved on the computer or sent, and a reload forgets it. The key names the box it was written in.
const kept = new Map();

export const keptText = (key) => kept.get(key) || "";

export function keepText(key, text) {
  if (typeof text === "string" && text.trim()) kept.set(key, text);
  else kept.delete(key);
}

export const chatKey = (taskId) => "chat:" + taskId;           // the box of a chat with an app
export const newChatKey = (officeId = "") => "new:" + officeId;    // the box of «New session», or of an office before it answers
export const CARD_KEY = "new-card";                            // a first message whose confirmation is still open

// What waits for the box of «New session», or of an office. The first one also takes back a message whose card was open.
export function takeNewText(officeId = "") {
  if (!officeId && kept.has(CARD_KEY)) {
    if (!kept.has(newChatKey())) kept.set(newChatKey(), kept.get(CARD_KEY));
    kept.delete(CARD_KEY);
  }
  return keptText(newChatKey(officeId));
}
