// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Pure display-name formatting for internal identifiers (UX-T25): turns "__" into " · ", "_" and "-" into spaces,
// capitalizes the start of each part while preserving accents and acronyms, and leaves person-written names untouched.

export function readableName(id) {
  if (id === null || id === undefined) return "";
  const raw = String(id).trim();
  if (!raw) return "";
  return raw
    .split(/__+/)
    .map((part) => part.replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim())
    .filter(Boolean)
    .map((part) => {
      const [first, ...rest] = Array.from(part);
      return first.toUpperCase() + rest.join("");
    })
    .join(" · ");
}

// A server payload sometimes places an internal identifier into `name` (for example an agent code like "menu_writer").
// Treat whitespace-free snake/kebab/id-identical tokens as codes so person-written names stay verbatim.
export function isCodeLike(text, id = "") {
  if (typeof text !== "string") return false;
  const trimmed = text.trim();
  if (!trimmed) return true;
  if (id && trimmed === String(id).trim()) return true;
  if (/\s/.test(trimmed)) return false;
  return /_/.test(trimmed) || /^[a-z0-9]+(?:-[a-z0-9]+)+$/.test(trimmed);
}

export function displayName(humanName, id) {
  const given = typeof humanName === "string" ? humanName.trim() : "";
  if (given && !isCodeLike(given, id)) return given;
  return readableName(given || id) || String(id || given || "").trim();
}

export function duplicateDisplayNames(items, getName) {
  const counts = new Map();
  for (const item of Array.isArray(items) ? items : []) {
    const label = getName(item);
    if (!label) continue;
    counts.set(label, (counts.get(label) || 0) + 1);
  }
  const duplicates = new Set();
  for (const [label, count] of counts) {
    if (count > 1) duplicates.add(label);
  }
  return duplicates;
}
