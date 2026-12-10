// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// GUI5-T31c: the text of one waiting task. Pure, so Node can test it. Simple mode shows the title and a plain state, never the task id
// or a raw state value; advanced mode shows what it showed before.
import "./i18n.js";
import { t } from "../../js/i18n.js";

export function waitingTaskText(task, mode = "advanced") {
  const title = typeof task?.title === "string" ? task.title.trim() : "";
  const label = task?.label?.text;
  if (mode === "simple") {
    return { title: title || t("ext.task_waiting.untitled"), state: label || t("ext.task_waiting.state_waiting") };
  }
  return { title: task.id + " · " + (task.title || task.id), state: label || task.state };
}
