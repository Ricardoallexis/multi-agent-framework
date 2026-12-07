// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Pure, bounded description of a step output. The caller renders every value as text.

export const MAX_DEPTH = 3;
export const LONG_TEXT = 240;

export function readable(value, depth = 0) {
  if (value === null || value === undefined) return { kind: "text", text: "—" };
  if (depth >= MAX_DEPTH && typeof value === "object") {
    return { kind: "text", text: Array.isArray(value) ? "[Lista]" : "{Objeto}" };
  }
  if (Array.isArray(value)) {
    if (value.length && value.every((item) => item && typeof item === "object" && !Array.isArray(item))) {
      const columns = [...new Set(value.flatMap((item) => Object.keys(item)))];
      return { kind: "table", columns, rows: value.map((item) => columns.map((column) => readable(item[column], depth + 1))) };
    }
    return { kind: "list", items: value.map((item) => readable(item, depth + 1)) };
  }
  if (typeof value === "object") {
    return { kind: "fields", fields: Object.entries(value).map(([name, item]) => ({ name, value: readable(item, depth + 1) })) };
  }
  const text = String(value);
  return { kind: text.length > LONG_TEXT || text.includes("\n") ? "long" : "text", text };
}

// snake_case ids in any case (run_id, RUN_ID, ID) and camelCase ids (stepId, runUUID); words like valid or paid stay.
const internalId = (name) => /(?:^|_)(?:id|uuid)$/i.test(name) || /[a-z0-9](?:Id|ID|Uuid|UUID)$/.test(name);
const hasContent = (value) => value != null && (typeof value !== "string" || value.trim() !== "") &&
  (typeof value !== "object" || Object.keys(value).length > 0);

// Only the open, simple thread uses this projection. The complete value stays available as JSON. keepIds: the person's own
// request is never metadata, so an input named like an ID still shows its value there.
function projectSimple(value, labels, depth, keepIds) {
  if (!hasContent(value)) return null;
  if (depth >= MAX_DEPTH && value && typeof value === "object") return readable(value, depth);
  if (Array.isArray(value)) {
    const items = value.map((item) => projectSimple(item, null, depth + 1, keepIds)).filter((item) => item !== null);
    return items.length ? { kind: "list", items } : null;
  }
  if (value && typeof value === "object") {
    const items = Object.entries(value).filter(([name]) => keepIds || !internalId(name))
      .map(([name, item]) => ({ label: labels && typeof labels[name] === "string" ? labels[name].trim() : "",
        value: projectSimple(item, null, depth + 1, keepIds) })).filter(({ value: item }) => item !== null);
    if (!items.length) return null;
    if (items.length === 1 && !items[0].label) return items[0].value;
    return { kind: "prose", items };
  }
  return readable(value, depth);
}

export function simpleReadable(value, labels = null, depth = 0, keepIds = false) {
  return projectSimple(value, labels, depth, keepIds) || { kind: "text", text: "—" };
}
