// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// «Personalizar» (GUI3-T07, route #customize): what the person chooses to see. UX-T24: it starts with the mode (it changes the whole
// application, so it is in no block) and has three blocks that fold, in the order of CUSTOMIZE_GROUPS (customize-model.js):
// «Idioma y aspecto» (the language, the accent colours, the help, which is the same state as F1, and the quick guide), «Avisos y
// uso» (the browser notifications, with the switch of js/notifications-switch.js, what a review chain does with agy's usage warning,
// ORQ-T73a, and how far one acceptance under 10 % reaches, ORQ-T73b) and «Organizar la pantalla» («Más herramientas», links to the
// screens without a row of their own, and, in advanced mode only, the pinned sections of the sidebar and the cards of «Contexto»).
// Last is «Restablecer». Every choice is kept through shell-state.js; when the browser does not remember, the screen says so and the
// choices last while the page stays open. The blocks change what is shown, never what can be done: nothing is removed from the
// application, and simple mode does not change what the advanced blocks keep.
import { html, useEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { apiGet, apiPut } from "./api.js";
import { ACCENTS, LANGUAGE_CHOICES, cardRows, moreToolRows, pinnableSections, startingGroups, togglePinned, withCardMode, withGroup } from "./customize-model.js";
import { CARD_MODES } from "./context-model.js";
import { Help, helpFor } from "./help.js";
import { isRegisteredView, registeredSlots } from "./extensions.js";
import { saveMode, visibleIn } from "./gui-mode.js";   // SIM-T02
import { NotificationsSwitch, notificationPermission } from "./notifications-switch.js";   // UX-T02: the switch of UX-T03
import { onChoiceChange, readAccent, readCardModes, readHelpMode, readPinnedSections, resetChoices, storageRemembers, writeAccent, writeCardModes, writeHelpMode, writePinnedSections } from "./shell-state.js";
import { requestQuickGuide } from "./quick-guide-model.js";   // GUI4-T06
import { routeHref } from "./route.js";
import { Icon } from "./ui/icon.js";
import { languageChoice, setLanguage, t } from "./i18n.js";

// UX-T02: «Más herramientas», in this order. «Paquetes» is a built-in screen; the other three are extension views. A link is
// drawn only when its screen is in `sections`, an extension view is registered, and the screen is visible in the mode (the rule
// lives in customize-model.js, where the sidebar reads it too). GUI5-T53: each row also has a toggle that pins it to the sidebar.
const moreTools = (sections, mode) => moreToolRows(sections, mode, isRegisteredView).filter((tool) => visibleIn(tool, mode));

// The line under the notifications switch when the browser cannot be asked: the same texts the switch says after a click.
const PERMISSION_NOTES = { denied: "pending.notifications_denied", unsupported: "pending.notifications_unsupported" };
const permissionNote = () => (PERMISSION_NOTES[notificationPermission()] ? t(PERMISSION_NOTES[notificationPermission()]) : "");

// ORQ-T73a: what a confirmed review chain does when Antigravity (agy) warns that little of its quota is left. «ask» (the
// default) stops the step and asks in the chat; «accept_on_confirm» accepts those warnings when the chain is confirmed.
const CHAIN_QUOTA_PATH = "/gui/api/settings/chain-quota-warning";
const CHAIN_QUOTA_MODES = ["ask", "accept_on_confirm"];
// ORQ-T73b: when the person accepts agy's warning under 10 % in a review chain, «one_step» (the default) covers that step
// only; «whole_chain» also covers the next agy steps of that same chain while it runs.
const CHAIN_SCOPE_PATH = "/gui/api/settings/chain-quota-accept-scope";
const CHAIN_SCOPE_MODES = ["one_step", "whole_chain"];

// GUI5-T59: one of those settings, which the server keeps for every browser. `saved` is what the server said, null while it is
// not known: no option is marked then, because the one already in place still applies and this screen cannot say which it is.
// `read` is "first", "ok", "failed" or "again" (the person pressed «Read again»); `sending` is the option of the PUT in the air.
// UX-T24: each read or save that fails calls `onError`, which opens the block of the setting so its line is in view; the person can
// fold it again while the error is still there.
function useServerChoice(path, modes, token, onError) {
  const [state, setState] = useState({ saved: null, sending: null, read: "first", refused: false });
  const turn = useRef(0);          // a newer read, or a choice the server took, makes the answer of an older read worth nothing
  const sending = useRef(false);   // one PUT at a time, also between two events of the same draw
  const group = useRef(null);
  const refocus = useRef(false);
  const read = () => {
    const mine = ++turn.current;
    const settle = (change) => { if (mine === turn.current) { setState((now) => ({ ...now, ...change })); if (change.read === "failed") onError(); } };
    apiGet(path, token).then((data) => settle(modes.includes(data?.mode) ? { saved: data.mode, read: "ok" } : { read: "failed" }),
      () => settle({ read: "failed" }));
  };
  useEffect(() => { read(); return () => { turn.current += 1; }; }, [token]);
  useEffect(() => {   // «Read again» goes away once the value is known: its focus goes to the marked option, unless it moved on
    if (state.read !== "ok" || !refocus.current) return;
    refocus.current = false;
    if (!document.activeElement || document.activeElement === document.body) group.current?.querySelector?.("input:checked")?.focus();
  }, [state.read]);
  return {
    group, read: state.read, refused: state.refused, saving: state.sending !== null, value: state.sending ?? state.saved,
    choose: (mode) => {   // with nothing marked any option is saved, the default one too; a refusal goes back to what is known
      if (sending.current || mode === state.saved) return;
      sending.current = true;
      setState((now) => ({ ...now, sending: mode, refused: false }));
      const settle = (change) => { sending.current = false; setState((now) => ({ ...now, sending: null, ...change })); };
      apiPut(path, token, { mode }).then((data) => {
        turn.current += 1;
        settle({ saved: modes.includes(data?.mode) ? data.mode : mode, read: "ok" });
      }, () => { settle({ refused: true }); onError(); });
    },
    // A disabled radio would drop the keyboard focus, so while it saves the click is held and the mark stays where it was.
    hold: (event) => { if (sending.current) event.preventDefault(); },
    readAgain: () => {
      if (sending.current || state.read !== "failed") return;
      refocus.current = true;
      setState((now) => ({ ...now, read: "again", refused: false }));
      read();
    },
  };
}

// UX-T24: one block that folds. The line under its title says what is inside, also while it is folded.
function Group({ id, open, onFold, children }) {
  return html`<details class="customize-group" open=${open} onToggle=${(event) => onFold(id, event.currentTarget.open)}>
    <summary class="customize-group-head"><span class="customize-group-text">
      <h3 class="customize-group-title">${t("customize.group_" + id)}</h3>
      <span class="customize-group-info">${t("customize.group_" + id + "_info")}</span>
    </span></summary>
    <div class="customize-group-body">${children}</div>
  </details>`;
}

// UX-T24: the long explanation of a setting, folded right below it.
const MoreInfo = ({ text }) => html`<details class="customize-more"><summary>${t("customize.more_info")}</summary><p class="muted small">${text}</p></details>`;

export function Customize({ token, sections, mode = "advanced" }) {
  const [remembers] = useState(storageRemembers);
  const [pinned, setPinned] = useState(readPinnedSections);
  const [modes, setModes] = useState(readCardModes);
  const [helpOn, setHelpOn] = useState(readHelpMode);
  const [accent, setAccent] = useState(readAccent);
  const [language, setSelectedLanguage] = useState(languageChoice);
  const [modeError, setModeError] = useState(false);   // SIM-T02: the server did not take the new mode
  const [notice, setNotice] = useState(permissionNote);   // UX-T02: what the notifications switch said last
  const [groups, setGroups] = useState(startingGroups);   // UX-T24: which blocks are open, kept while the screen is open
  const fold = (id, open) => setGroups((now) => withGroup(now, id, open));
  const showNotices = () => fold("notices", true);
  const chainQuota = useServerChoice(CHAIN_QUOTA_PATH, CHAIN_QUOTA_MODES, token, showNotices);   // ORQ-T73a
  const chainScope = useServerChoice(CHAIN_SCOPE_PATH, CHAIN_SCOPE_MODES, token, showNotices);   // ORQ-T73b
  useEffect(() => onChoiceChange((change) => {   // the change carries its value, so it shows even when nothing is stored
    if (change.pinned) setPinned(change.pinned);
    if (change.modes) setModes(change.modes);
    if ("help" in change) setHelpOn(change.help);
    if (change.accent) setAccent(change.accent);
  }), []);
  const rows = pinnableSections(sections, pinned, mode);
  const toggleMode = (event) => {   // the server keeps the mode (POST /gui/api/settings/mode); the page redraws without reloading
    setModeError(false);
    saveMode(token, event.target.checked ? "advanced" : "simple").catch(() => setModeError(true));
  };
  const cards = cardRows(registeredSlots(), modes);
  const tools = moreTools(sections, mode);
  return html`<div class="customize">
    ${!remembers && html`<p class="message small" role="status">${t("customize.storage_warning")}</p>`}
    <section class="customize-block" aria-label=${t("customize.mode")}>
      <h3 class="customize-title">${t("customize.mode")}</h3>
      <p class="customize-mode-info muted small">${t("customize.mode_info")}</p>
      <label class="check-inline">
        <input type="checkbox" checked=${mode === "advanced"} ...${helpFor("customize.advanced_mode")} onChange=${toggleMode} />
        ${t("customize.advanced")}</label>
      <${Help} topic="customize.advanced_mode" compact=${true} />
      ${modeError && html`<p class="message error small" role="alert">${t("customize.mode_error")}</p>`}
    </section>
    <${Group} id="look" open=${groups.look} onFold=${fold}>
      <section class="customize-block" aria-label=${t("customize.language")}>
        <h4 class="customize-title">${t("customize.language")}</h4>
        <fieldset class="customize-card">
          <legend>${t("customize.language")}</legend>
          <${Help} topic="customize.language" compact=${true} />
          <div class="customize-modes">
            ${LANGUAGE_CHOICES.map((id) => html`<label key=${id} class="check-inline">
              <input type="radio" name="language" value=${id} checked=${language === id}
                ...${helpFor("customize.language")} onChange=${() => { setLanguage(id); setSelectedLanguage(id); }} />
              ${t("customize.language_" + id)}</label>`)}
          </div>
        </fieldset>
      </section>
      <section class="customize-block" aria-label=${t("customize.appearance")}>
        <h4 class="customize-title">${t("customize.appearance")}</h4>
        <p class="muted small">${t("customize.colors_info")}</p>
        <fieldset class="customize-card">
          <legend>${t("customize.palette")}</legend>
          <${Help} topic="customize.accent" compact=${true} />
          <div class="customize-modes">
            ${ACCENTS.map((option) => html`<label key=${option.id} class="check-inline accent-option">
              <input type="radio" name="accent" value=${option.id} checked=${accent === option.id}
                ...${helpFor("customize.accent")} onChange=${() => writeAccent(option.id)} />
              <span class="accent-swatch" data-accent=${option.id} aria-hidden="true"></span>
              ${t("customize.accent_" + option.id)}</label>`)}
          </div>
        </fieldset>
      </section>
      <section class="customize-block" aria-label=${t("customize.help")}>
        <h4 class="customize-title">${t("customize.help")}</h4>
        <div class="customize-switch-row">
          <button type="button" class="switch" role="switch" aria-checked=${helpOn ? "true" : "false"} aria-labelledby="customize-help-label"
            ...${helpFor("customize.help")} onClick=${() => writeHelpMode(!helpOn)}></button>
          <span id="customize-help-label" class="customize-switch-label">${t("customize.show_help")}</span>
          <span class="switch-state" aria-hidden="true">${helpOn ? t("customize.help_on") : t("customize.help_off")}</span>
        </div>
        <${Help} topic="customize.help" compact=${true} />
        <div class="customize-actions">
          <button type="button" class="btn secondary" aria-haspopup="dialog" ...${helpFor("shell.quick_guide", { scope: "customize" })} onClick=${() => requestQuickGuide()}>${t("quick_guide.title")}</button>
          <${Help} topic="shell.quick_guide" scope="customize" compact=${true} />
        </div>
      </section>
    <//>
    <${Group} id="notices" open=${groups.notices} onFold=${fold}>
      <section class="customize-block" aria-label=${t("customize.notifications")}>
        <h4 class="customize-title">${t("customize.notifications")}</h4>
        <div class="customize-actions"><${NotificationsSwitch} onNotice=${setNotice} /></div>
        ${notice && html`<p class="customize-notice muted small" role="status">${notice}</p>`}
      </section>
      <section class="customize-block" aria-label=${t("customize.chain_quota_warning")}>
        <h4 class="customize-title">${t("customize.chain_quota_warning")}</h4>
        <fieldset class="customize-card" ref=${chainQuota.group}>
          <legend>${t("customize.chain_quota_warning_legend")}</legend>
          <${Help} topic="customize.chain_quota_warning" compact=${true} />
          <div class="customize-modes">
            ${CHAIN_QUOTA_MODES.map((id) => html`<label key=${id} class="check-inline">
              <input type="radio" name="chain-quota-warning" value=${id} checked=${chainQuota.value === id} aria-disabled=${chainQuota.saving ? "true" : undefined}
                ...${helpFor("customize.chain_quota_warning")} onClick=${chainQuota.hold} onChange=${() => chainQuota.choose(id)} />
              ${t("customize.chain_quota_warning_" + id)}</label>`)}
          </div>
        </fieldset>
        <${MoreInfo} text=${t("customize.chain_quota_warning_info")} />
        <${UnreadChoice} choice=${chainQuota} scope="chain-quota-warning" unread=${t("customize.chain_quota_warning_read_error")} />
        ${chainQuota.refused && html`<p class="message error small" role="alert">${t("customize.chain_quota_warning_save_error")}</p>`}
        <fieldset class="customize-card" ref=${chainScope.group}>
          <legend>${t("customize.chain_quota_accept_scope")}</legend>
          <${Help} topic="customize.chain_quota_accept_scope" compact=${true} />
          <div class="customize-modes">
            ${CHAIN_SCOPE_MODES.map((id) => html`<label key=${id} class="check-inline">
              <input type="radio" name="chain-quota-accept-scope" value=${id} checked=${chainScope.value === id} aria-disabled=${chainScope.saving ? "true" : undefined}
                ...${helpFor("customize.chain_quota_accept_scope")} onClick=${chainScope.hold} onChange=${() => chainScope.choose(id)} />
              ${t("customize.chain_quota_accept_scope_" + id)}</label>`)}
          </div>
        </fieldset>
        <${MoreInfo} text=${t("customize.chain_quota_accept_scope_info")} />
        <${UnreadChoice} choice=${chainScope} scope="chain-quota-accept-scope" unread=${t("customize.chain_quota_accept_scope_read_error")} />
        ${chainScope.refused && html`<p class="message error small" role="alert">${t("customize.chain_quota_warning_save_error")}</p>`}
      </section>
    <//>
    ${(tools.length > 0 || mode === "advanced") && html`<${Group} id="screen" open=${groups.screen} onFold=${fold}>
      ${tools.length > 0 && html`<section class="customize-block" aria-label=${t("customize.more_tools")}>
        <h4 class="customize-title">${t("customize.more_tools")}</h4>
        <ul class="customize-tools">
          ${tools.map((tool) => html`<li key=${tool.id} class="customize-row">
            <a class="customize-tool" href=${routeHref(tool.id)}>
              <${Icon} name=${tool.icon} />
              <span class="customize-tool-text">
                <span class="customize-tool-name">${tool.label}</span>
                <span class="customize-tool-info">${t("customize.more_tools_info." + tool.id)}</span>
              </span>
            </a>
            <button type="button" class="btn secondary" aria-pressed=${pinned.includes(tool.id) ? "true" : "false"}
              aria-label=${t(pinned.includes(tool.id) ? "customize.unpin_tool_label" : "customize.pin_tool_label", { name: tool.label })}
              ...${helpFor("customize.pin_tool", { scope: tool.id })} onClick=${() => writePinnedSections(togglePinned(pinned, tool.id))}>${pinned.includes(tool.id) ? t("customize.unpin") : t("customize.pin")}</button>
            <${Help} topic="customize.pin_tool" scope=${tool.id} compact=${true} />
          </li>`)}
        </ul>
      </section>`}
      ${mode === "advanced" && html`<section class="customize-block" aria-label=${t("customize.sidebar")}>
        <h4 class="customize-title">${t("customize.sidebar")}</h4>
        <p class="muted small">${t("customize.sidebar_info")}</p>
        <ul class="customize-list">
          ${rows.map((row) => html`<li key=${row.id} class="customize-row">
            <span class="customize-name">${row.label}</span>
            <button type="button" class="btn secondary" aria-pressed=${row.pinned ? "true" : "false"} aria-label=${t("customize.pin_label", { name: row.label })}
              ...${helpFor("customize.pin", { scope: row.id })} onClick=${() => writePinnedSections(togglePinned(pinned, row.id))}>${t("customize.pin")}</button>
            <${Help} topic="customize.pin" scope=${row.id} compact=${true} />
          </li>`)}
        </ul>
      </section>
      <section class="customize-block" aria-label=${t("customize.context")}>
        <h4 class="customize-title">${t("customize.context")}</h4>
        <p class="muted small">${t("customize.context_info")}</p>
        ${cards.map((card) => html`<fieldset key=${card.name} class="customize-card">
          <legend>${t("customize.card_" + card.name) === "customize.card_" + card.name ? card.title : t("customize.card_" + card.name)}</legend>
          <${Help} topic="customize.card" scope=${card.name} compact=${true} />
          <div class="customize-modes">
            ${CARD_MODES.map((mode) => html`<label key=${mode} class="check-inline">
              <input type="radio" name=${"card-" + card.name} value=${mode} checked=${card.mode === mode}
                ...${helpFor("customize.card", { scope: card.name })} onChange=${() => writeCardModes(withCardMode(modes, card.name, mode))} />
              ${t("customize." + mode)}</label>`)}
          </div>
        </fieldset>`)}
      </section>`}
    <//>`}
    <div class="customize-actions">
      <button type="button" class="btn secondary" ...${helpFor("customize.reset")} onClick=${resetChoices}>${t("customize.reset")}</button>
      <${Help} topic="customize.reset" compact=${true} />
    </div>
  </div>`;
}

// GUI5-T59: the line of a setting that could not be read and «Read again», with the words the chat uses. Both stay while it reads
// again and while an option is saved, so the focus keeps its place and a refused save does not hide that the value is unknown.
function UnreadChoice({ choice, scope, unread }) {
  if (choice.read !== "failed" && choice.read !== "again") return null;
  const again = choice.read === "again";
  return html`<p class="message small" role="status">${again ? t("customize.chain_quota_reading") : unread}</p>
    <div class="customize-actions">
      <button type="button" class="btn secondary" aria-disabled=${again || choice.saving ? "true" : undefined}
        ...${helpFor("panel.retry", { scope })} onClick=${choice.readAgain}>${t("new_session.chain_confirm_reread")}</button>
      <${Help} topic="panel.retry" scope=${scope} compact=${true} />
    </div>`;
}
