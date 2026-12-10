// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// UX-T03: the browser notifications switch, moved unchanged out of «Pendientes» (pending.js) so «Ajustes» can show it too
// (UX-T02). It is off by default; the browser's permission is asked only from the person's click, and the choice is kept in
// this browser (shell-state.js). pending.js reads notificationPermission() and notificationsEnabled() before it notifies.
import { html, useState } from "../vendor/htm-preact-standalone.module.js";
import { Help, helpFor } from "./help.js";
import { t } from "./i18n.js";
import { readNotificationsEnabled, writeNotificationsEnabled } from "./shell-state.js";

let memoryNotifications = false;

export function notificationPermission() {
  try { return "Notification" in window ? window.Notification.permission : "unsupported"; } catch (_) { return "unsupported"; }
}

export function notificationsEnabled() {
  const saved = readNotificationsEnabled();
  return saved === null ? memoryNotifications : saved;
}

function storeNotificationsEnabled(value) {
  memoryNotifications = value;
  writeNotificationsEnabled(value);
}

// onNotice(text): where the result of a click is said. Without it, the switch says it in its own status line.
export function NotificationsSwitch({ onNotice = null }) {
  const [enabled, setEnabled] = useState(() => notificationPermission() === "granted" && notificationsEnabled());
  const [permission, setPermission] = useState(notificationPermission);
  const [ownNotice, setOwnNotice] = useState("");
  const setNotice = onNotice || setOwnNotice;

  const onNotificationsClick = async () => {
    if (!("Notification" in window)) {
      setNotice(t("pending.notifications_unsupported"));
      return;
    }
    let nextPermission = window.Notification.permission;
    if (nextPermission === "default") {
      try { nextPermission = await window.Notification.requestPermission(); } catch (_) { nextPermission = "denied"; }
    }
    setPermission(nextPermission);
    if (nextPermission === "granted") {
      const next = !enabled;
      storeNotificationsEnabled(next);
      setEnabled(next);
      setNotice(next ? t("pending.notifications_on") : t("pending.notifications_off"));
    } else {
      storeNotificationsEnabled(false);
      setEnabled(false);
      setNotice(t("pending.notifications_denied"));
    }
  };

  return html`<span class="pending-control">
      <button type="button" class="btn secondary small" aria-pressed=${enabled ? "true" : "false"}
        disabled=${permission === "unsupported" || permission === "denied"}
        ...${helpFor("pending.notifications")} onClick=${onNotificationsClick}>
        ${enabled ? t("pending.disable_notifications") : t("pending.enable_notifications")}
      </button>
      <${Help} topic="pending.notifications" compact=${true} />
    </span>
    ${!onNotice && ownNotice && html`<p class="pending-notice" role="status">${ownNotice}</p>`}`;
}
