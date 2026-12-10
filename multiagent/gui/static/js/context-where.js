// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Location details available from the subject already loaded by the right panel.
import { appLabel } from "./sidebar-model.js";
import { sourceLabel } from "./session-text.js";
import { t } from "./i18n.js";

// GUI5-T31b: the last name of a folder path, for the simple mode. Both separators; a trailing one is ignored.
export function folderName(path) {
  const text = String(path == null ? "" : path).trim();
  const parts = text.split(/[\\/]+/).filter(Boolean);
  return parts.length ? parts[parts.length - 1] : text;
}

export function contextWhere(subject, data, mode = "advanced") {
  if (!subject) return [];
  const app = subject.kind === "run" ? appLabel("workflow") : sourceLabel(String(subject.sessionId || "").split(":")[0]);
  const rows = [{ label: t("panel.where_app"), value: app }];
  const folder = subject.kind === "session" && data && data.summary && data.summary.cwd;
  if (typeof folder === "string" && folder.trim()) {
    rows.push(mode === "simple"
      ? { label: t("panel.work_folder"), value: folderName(folder), title: folder.trim() }
      : { label: t("panel.work_folder"), value: folder.trim() });
  }
  return rows;
}
