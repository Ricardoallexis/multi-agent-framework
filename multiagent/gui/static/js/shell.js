// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// App shell (GUI2-T02): the three zones around the views and the keyboard and responsive behaviour that goes with them.
//   banner   the brand corner: menu button (narrow screens), short title and test-model badge
//   nav      the left sidebar with connection and help; below ~900 px it is a drawer (Esc and the scrim close it)
//   main     the view of the current route
//   aside    the «Contexto» panel; closed by default, offered only with a session or run open, and the choice is remembered (shell-state.js)
// The sidebar and the panel content come in as props (sidebar.js, right-panel.js); this file only lays them out.
// UX-T01a: in simple mode the brand corner has a magnifier (Ctrl K) before «, a phone's top bar links to «Pendientes (n)», and the
// footer is one row (limits chip, «Personalizar», a «?» menu) with the connection shown as a dot while it is fine.
import { html, useState, useEffect, useLayoutEffect, useRef } from "../vendor/htm-preact-standalone.module.js";
import { Help, helpFor } from "./help.js";
import { localizedHelp } from "./help-text.js";
import { QuickGuide } from "./quick-guide.js";   // GUI4-T06
import { requestQuickGuide } from "./quick-guide-model.js";
import { Icon } from "./ui/icon.js";
import { ResizeHandle } from "./ui/resize-handle.js";
import { t } from "./i18n.js";
import { LimitsChip } from "./limits-chip.js";   // GUI4-T10
import { instanceLabel, onInstanceLabelChange } from "./instance.js";   // PRV-T01
import { navigate } from "./route.js";
import { currentMode, onModeChange } from "./gui-mode.js";   // UX-T01a
import { usePendingInbox } from "./pending.js";
import { announceSearchInSide, requestPalette, SEARCH_BLOCK_PX, searchInSideFor, TARGET_REACH_PX, setSearchInSide } from "./sidebar-model.js";
import { HIDE_BELOW, NARROW_QUERY, PANES, defaultPanelOpen, isHelpKey, isSidebarKey, keyWidth, onChoiceChange, readAccent, readHelpMode, readPaneWidth, readPanelOpen, readSideHidden, resolvePaneWidth, writeHelpMode, writePaneWidth, writePanelOpen, writeSideHidden } from "./shell-state.js";

// True while the media query matches; follows the window when it is resized.
function useMedia(query) {
  const read = () => { try { return window.matchMedia(query).matches; } catch (_) { return false; } };
  const [matches, setMatches] = useState(read);
  useEffect(() => {
    let list = null;
    try { list = window.matchMedia(query); } catch (_) { return undefined; }
    const update = () => setMatches(list.matches);
    update();
    list.addEventListener("change", update);
    return () => list.removeEventListener("change", update);
  }, [query]);
  return matches;
}

// GUI4-T03 (B1): the width of a pane goes to the .app element as a CSS variable through the CSSOM (style.setProperty): the CSP blocks a
// style attribute, not this. While dragging, the variable follows the pointer; a width below HIDE_BELOW px hides the pane when the
// pointer is released. The separator itself is ui/resize-handle.js.
const sideKeyWidth = (width, key, edge) => keyWidth("side", width, key, edge);
const panelKeyWidth = (width, key, edge) => keyWidth("panel", width, key, edge);

const focusable = (root) => (root ? root.querySelector("button:not([disabled]), input:not([disabled]), a[href]") : null);

// UX-T01a: on a phone the drawer is closed, so simple mode puts «Pendientes (n)» in the top bar while something waits.
function TopPending() {
  const { count } = usePendingInbox();
  return count > 0 ? html`<a class="top-pending" href="#pending">${t("shell.pending_short", { count })}</a>` : null;
}

// UX-T01a: the «?» of the simple footer is a menu with «Guía rápida» and «Mostrar ayudas». Opening it moves the focus to its first
// item; Tab, the arrows, Home and End move through the items; Esc, a click outside or leaving it with Tab closes it, and Esc gives
// the focus back to «?». «Mostrar ayudas» is a menu checkbox (aria-checked): ARIA has no aria-pressed for a menu item.
function HelpMenu({ helpOn, onToggleHelp }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null);
  const trigger = useRef(null);
  const guideItem = useRef(null);
  const helpItem = useRef(null);
  const stepsItem = useRef(null);
  const items = () => [guideItem.current, helpItem.current, stepsItem.current].filter(Boolean);
  const close = (refocus) => { setOpen(false); if (refocus && trigger.current) trigger.current.focus(); };
  useLayoutEffect(() => {   // at once, so a quick key after the click already reaches the first item
    if (!open) return;
    const first = items()[0];
    if (first) first.focus();
  }, [open]);
  useEffect(() => {
    if (!open) return undefined;
    const onPointer = (event) => { if (box.current && !box.current.contains(event.target)) setOpen(false); };
    document.addEventListener("pointerdown", onPointer);
    return () => document.removeEventListener("pointerdown", onPointer);
  }, [open]);
  const onKeyDown = (event) => {
    if (!open || event.defaultPrevented) return;
    if (event.key === "Escape") { event.preventDefault(); close(true); return; }
    const list = items();
    const at = list.indexOf(document.activeElement);
    const next = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: list.length - 1 }[event.key];
    if (next === undefined || !list.length) return;
    event.preventDefault();
    list[(next + list.length) % list.length].focus();
  };
  const onFocusOut = (event) => {
    if (open && box.current && (!event.relatedTarget || !box.current.contains(event.relatedTarget))) setOpen(false);
  };
  const guide = () => { close(true); requestQuickGuide(); };
  const toggle = () => { onToggleHelp(); close(true); };
  const firstSteps = () => { close(false); navigate("start"); };   // UX-T06: always offered, with or without missing steps
  return html`<div class="panel-tool help-menu-tool" ref=${box} onKeyDown=${onKeyDown} onFocusOut=${onFocusOut}>
    <button type="button" class="tool-btn help-menu-btn" ref=${trigger} aria-haspopup="menu" aria-expanded=${open ? "true" : "false"}
      aria-controls="help-menu" aria-label=${t("shell.help_menu")} ...${helpFor("shell.help_menu", { scope: "footer" })}
      onClick=${() => setOpen(!open)}><span aria-hidden="true">?</span></button>
    <${Help} topic="shell.help_menu" scope="footer" compact=${true} />
    <div id="help-menu" class="help-menu popover-surface" role="menu" aria-label=${t("shell.help_menu")} hidden=${!open}>
      <button type="button" class="help-menu-item" role="menuitem" aria-haspopup="dialog" ref=${guideItem}
        ...${helpFor("shell.help_menu", { scope: "footer" })} onClick=${guide}><${Icon} name="help" />${t("quick_guide.open")}</button>
      <button type="button" class="help-menu-item" role="menuitemcheckbox" aria-checked=${helpOn ? "true" : "false"} ref=${helpItem}
        ...${helpFor("shell.help_menu", { scope: "footer" })} onClick=${toggle}><${Icon} name=${helpOn ? "check" : "help"} />${t("shell.show_help")}</button>
      <button type="button" class="help-menu-item" role="menuitem" ref=${stepsItem}
        ...${helpFor("shell.help_menu", { scope: "footer" })} onClick=${firstSteps}><${Icon} name="check" />${t("shell.first_steps")}</button>
    </div>
  </div>`;
}

// GUI3-T04: `hasSubject` is true while a session or a run is open; only then is «Contexto» offered. `contextDot` says that
// a card of the closed panel has content.
export function Shell({ status, statusText, mock, sidebar, panel, hasSubject = false, contextDot = false, children }) {
  const [label, setLabel] = useState(instanceLabel);   // PRV-T01: the instance label follows the session read of main.js
  const labelHelp = label && localizedHelp("shell.instance_label");
  const labelHelpEntry = labelHelp && { ...labelHelp, more: [t("shell.instance_label_name", { label }), labelHelp.hint, ...labelHelp.more] };
  useEffect(() => onInstanceLabelChange(setLabel), []);
  const narrow = useMedia(NARROW_QUERY);
  const [mode, setMode] = useState(currentMode);   // UX-T01a: main.js follows the server's mode; the shell follows the same value
  useEffect(() => onModeChange(setMode), []);
  const simple = mode === "simple";
  const [drawer, setDrawer] = useState(false);
  const [desktopPanelOpen, setDesktopPanelOpen] = useState(() => readPanelOpen(defaultPanelOpen()));
  const [mobilePanelOpen, setMobilePanelOpen] = useState(false);
  const [helpOn, setHelpOn] = useState(readHelpMode);   // GUI3-T02: the "?" blocks show only in help mode
  const [accent, setAccent] = useState(readAccent);   // GUI3-T09: the palette; app.css gives its colours by data-accent
  const [sideHidden, setSideHidden] = useState(readSideHidden);   // GUI4-T03: Ctrl+B, the hide button and the edge tab
  const [sideWidth, setSideWidth] = useState(() => readPaneWidth("side") || PANES.side.def);
  const [panelWidth, setPanelWidth] = useState(() => readPaneWidth("panel") || PANES.panel.def);
  const appRef = useRef(null);
  const panelButton = useRef(null);   // the «Contexto» button of the top bar (narrow screens)
  const panelBox = useRef(null);
  const sideHideButton = useRef(null);
  const edgeSideButton = useRef(null);
  const helpRef = useRef(helpOn);
  helpRef.current = helpOn;
  const drawerOpen = drawer && narrow;
  const panelOpen = narrow ? mobilePanelOpen : desktopPanelOpen;
  const panelShown = panelOpen && hasSubject;
  // UX-T01c: the width the sidebar really has (--side-w on .app, however it was set); the stored choice is the fallback.
  const [drawnSide, setDrawnSide] = useState(null);
  useEffect(() => {
    const app = appRef.current;
    if (!app || typeof MutationObserver !== "function" || typeof getComputedStyle !== "function") return undefined;
    const read = () => {
      try {
        const px = parseFloat(getComputedStyle(app).getPropertyValue("--side-w"));
        setDrawnSide(Number.isFinite(px) ? px : null);
      } catch (_) { setDrawnSide(null); }
    };
    read();
    const watcher = new MutationObserver(read);
    watcher.observe(app, { attributes: true, attributeFilter: ["style"] });
    return () => watcher.disconnect();
  }, []);
  // UX-T01c: with the normal sidebar the magnifier stays on top, unless the brand corner has no room for it (a long instance label, test-model badge).
  // The corner is crowded when its contents, the magnifier block and the 10 px reach of the touch targets on both sides do not fit.
  const [crowded, setCrowded] = useState(false);
  const [, setWidthTick] = useState(0);   // the corner is measured again whenever the window is resized
  useEffect(() => {
    const again = () => setWidthTick((n) => n + 1);
    window.addEventListener("resize", again);
    return () => window.removeEventListener("resize", again);
  }, []);
  useLayoutEffect(() => {
    const bar = appRef.current && appRef.current.querySelector(".topbar");
    let next = false;
    try {
      if (bar && simple && !narrow && typeof getComputedStyle === "function" && bar.clientWidth > 0) {
        const style = getComputedStyle(bar);
        const kids = [...bar.children].filter((el) => getComputedStyle(el).display !== "none" && !el.classList.contains("top-search"));
        const gap = parseFloat(style.columnGap) || 0;
        const used = kids.reduce((sum, el) => sum + el.getBoundingClientRect().width, 0) + gap * kids.length
          + (parseFloat(style.paddingLeft) || 0) + (parseFloat(style.paddingRight) || 0) + SEARCH_BLOCK_PX + TARGET_REACH_PX;
        next = used > bar.clientWidth + 0.5;
      }
    } catch (_) { next = false; }
    if (next !== crowded) setCrowded(next);
  });
  const sideGone = sideHidden && !narrow;   // below 900 px the bar is the drawer: «hidden» does not apply
  // UX-T01c: on a phone and with the narrow sidebar «Buscar» is a row of the sidebar, not the magnifier of the top bar.
  const searchInSide = searchInSideFor({ simple, narrow, sideGone, sideWidth: drawnSide ?? sideWidth, crowded });
  setSearchInSide(searchInSide);
  useLayoutEffect(() => { announceSearchInSide(); }, [searchInSide]);
  const menuButton = useRef(null);
  const sidebarBox = useRef(null);
  const mainBox = useRef(null);
  const overlay = panelShown && narrow;   // below 900 px the panel is laid over the content
  const state = useRef({ open: false, restore: false, was: false, toMain: false, overlay: false, panelWas: false, panelRestore: false, sideFocus: false });
  state.current.open = drawerOpen;
  state.current.overlay = overlay;
  state.current.narrow = narrow;
  state.current.sideHidden = sideHidden;

  const closeDrawer = (restoreFocus) => { state.current.restore = restoreFocus; setDrawer(false); };
  const toggleDrawer = () => { if (drawerOpen) closeDrawer(true); else setDrawer(true); };
  const togglePanel = () => {
    if (state.current.narrow) {
      if (mobilePanelOpen) closePanelOverlay(true); else setMobilePanelOpen(true);
      return;
    }
    const next = !desktopPanelOpen;
    setDesktopPanelOpen(next);
    writePanelOpen(next);
  };
  const closePanelOverlay = (restoreFocus) => { state.current.panelRestore = restoreFocus; setMobilePanelOpen(false); };
  const toggleSide = (hide) => { state.current.sideFocus = true; setSideHidden(hide); writeSideHidden(hide); };
  // The end of a drag (px = where the edge ended) or a key: a width inside the range, or the pane hidden at the edge.
  const commitWidth = (kind, px) => {
    const next = resolvePaneWidth(kind, px);
    applyWidths(kind === "side" && !next.hidden ? next.width : sideWidth, kind === "panel" && !next.hidden ? next.width : panelWidth);   // a drop that hides puts the old width back
    if (next.hidden) {
      if (kind === "side") toggleSide(true); else { setDesktopPanelOpen(false); writePanelOpen(false); }
    } else if (kind === "side") { setSideWidth(next.width); writePaneWidth("side", next.width); }
    else { setPanelWidth(next.width); writePaneWidth("panel", next.width); }
  };
  const measureWidth = (kind) => (event) => {
    const box = appRef.current ? appRef.current.getBoundingClientRect() : { left: 0, right: window.innerWidth };
    return kind === "side" ? event.clientX - box.left : box.right - event.clientX;
  };
  const previewWidth = (kind) => (px) => {
    const app = appRef.current;
    if (!app) return;
    try { app.style.setProperty("--" + kind + "-w", resolvePaneWidth(kind, px).width + "px"); } catch (_) { /* no CSSOM: the drop still applies the width */ }
    app.setAttribute("data-resizing", px < HIDE_BELOW ? "hide" : "on");
  };
  const resetWidth = (kind) => {
    if (kind === "side") setSideWidth(PANES.side.def); else setPanelWidth(PANES.panel.def);
    writePaneWidth(kind, null);
  };
  const toggleHelp = () => { const next = !helpRef.current; helpRef.current = next; setHelpOn(next); writeHelpMode(next); };

  // «Personalizar» changes help mode too (GUI3-T07): it is the same state.
  useEffect(() => onChoiceChange((change) => { if ("help" in change) { helpRef.current = change.help; setHelpOn(change.help); } }), []);

  useEffect(() => onChoiceChange((change) => { if (change.accent) setAccent(change.accent); }), []);

  // The stored widths reach the grid as CSS variables; with the default width the variable is removed, so the stylesheet decides.
  const applyWidths = (side, panelPx) => {
    const app = appRef.current;
    if (!app) return;
    try {
      for (const [kind, value] of [["side", side], ["panel", panelPx]]) {
        const name = "--" + kind + "-w";
        if (value === PANES[kind].def) app.style.removeProperty(name); else app.style.setProperty(name, value + "px");
      }
    } catch (_) { /* a browser without the CSSOM keeps the default widths */ }
    app.removeAttribute("data-resizing");
  };
  useEffect(() => { applyWidths(sideWidth, panelWidth); }, [sideWidth, panelWidth]);

  // Ctrl+B hides and shows the sidebar; «Nueva conversación» has no key of its own.
  useEffect(() => {
    const onSideKey = (event) => {
      if (!isSidebarKey(event) || state.current.narrow) return;
      if (document.querySelector("dialog[open]")) return;   // GUI4-T06: with a dialog open the bar stays as it is
      event.preventDefault();
      toggleSide(!state.current.sideHidden);
    };
    document.addEventListener("keydown", onSideKey);
    return () => document.removeEventListener("keydown", onSideKey);
  }, []);

  // F1 toggles help mode (the browser's own help is cancelled); no other key is captured. If a browser does not let the
  // page intercept F1, the "Ayuda" button does the same.
  useEffect(() => {
    const onHelpKey = (event) => {
      if (!isHelpKey(event)) return;
      event.preventDefault();
      toggleHelp();
    };
    document.addEventListener("keydown", onHelpKey);
    return () => document.removeEventListener("keydown", onHelpKey);
  }, []);

  // Esc closes the drawer, or else the panel laid over the content on a narrow screen (GUI4-T03). It listens in the capture phase and
  // marks the key as handled, so the session screen (which goes back to the list with Esc) leaves it alone; an open "?" help and
  // the Ctrl+K dialog still get their own Esc first.
  useEffect(() => {
    const onKey = (event) => {
      if (event.key !== "Escape" || event.isComposing || !(state.current.open || state.current.overlay)) return;
      if (event.target && event.target.closest && event.target.closest(".help-block.open, dialog[open], .limits:has(> .limits-popover:not([hidden])), .help-menu-tool:has(> .help-menu:not([hidden]))")) return;   // the Ctrl+K dialog closes itself; GUI4-T10: so does the limits popover; UX-T01a: and the «?» menu
      event.preventDefault();
      if (state.current.open) closeDrawer(true); else closePanelOverlay(true);
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, []);

  useEffect(() => { if (!narrow) { setDrawer(false); setMobilePanelOpen(false); } }, [narrow]);

  // Opening moves the focus into the drawer; closing with Esc, the menu button or the scrim gives it back to the button.
  // Closing because the address changed with no click (GUI3-T07) moves it to the new view.
  useEffect(() => {
    if (drawerOpen) {
      const first = focusable(sidebarBox.current);
      if (first) first.focus();
    } else if (state.current.was && state.current.toMain && mainBox.current) {
      mainBox.current.focus();
    } else if (state.current.was && state.current.restore && menuButton.current) {
      menuButton.current.focus();
    }
    state.current.toMain = false;
    state.current.was = drawerOpen;
  }, [drawerOpen]);

  // The panel laid over the content takes the focus when it opens and gives it back to the top-bar button when it closes.
  useEffect(() => {
    if (overlay) {
      if (panelBox.current) panelBox.current.focus();
    } else if (state.current.panelWas && state.current.panelRestore && panelButton.current) {
      panelButton.current.focus();
    }
    state.current.panelRestore = false;
    state.current.panelWas = overlay;
  }, [overlay]);

  // Hiding the sidebar moves the focus to the edge tab, showing it to the hide button, so it never stays on a hidden node.
  useEffect(() => {
    const topbar = appRef.current ? appRef.current.querySelector(".topbar") : null;
    if (topbar) topbar.inert = sideGone;   // the brand corner is out of the tab order while the sidebar is hidden
    if (!state.current.sideFocus) return;
    state.current.sideFocus = false;
    const target = sideGone ? edgeSideButton.current : sideHideButton.current;
    if (target) target.focus();
  }, [sideGone]);

  // Any change of address while the drawer is open closes it, also a route opened with Intro in the Ctrl+K dialog
  // (GUI3-T07), which is not a click (a click on a link already closed it in onSidebarClick).
  useEffect(() => {
    const onHash = () => { if (state.current.open) { state.current.toMain = true; closeDrawer(false); } };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // A link or navigation button inside the drawer closes it: the view behind changes.
  const onSidebarClick = (event) => {
    if (!state.current.open) return;
    const target = event.target;
    if (target && target.closest && target.closest("a[href], [data-nav]")) closeDrawer(false);
  };

  // The skip link does not change the address (the address is the router's), it moves the focus.
  const skip = (event) => {
    event.preventDefault();
    if (mainBox.current) mainBox.current.focus();
  };

  /* GUI4-T10 */
  const limitsSlot = html`<div class="side-slot" data-slot="limits"><${LimitsChip} /></div>`;
  const customizeTool = html`<div class="panel-tool">
          <button type="button" class="tool-btn footer-customize" data-nav ...${helpFor("shell.customize")} onClick=${() => navigate("customize")}><${Icon} name="settings" />${t("shell.customize")}</button>
          <${Help} topic="shell.customize" compact=${true} />
        </div>`;
  // UX-T01a: while the connection is fine only its dot shows; the words stay for screen readers, and show when it is not fine.
  const fine = status === "connected";
  const connection = html`<span class=${"side-connection " + status + (fine ? " dot-only" : "")} role="status" aria-live="polite"><span class="side-connection-dot" aria-hidden="true"></span><span class=${fine ? "sr-only" : "side-connection-text"}>${statusText}</span></span>`;

  return html`<div class="app" data-help=${helpOn ? "on" : "off"} data-accent=${accent} data-drawer=${drawerOpen ? "open" : "closed"} data-panel=${panelShown ? "open" : "closed"} data-side=${sideGone ? "hidden" : "shown"} ref=${appRef}>
    <a class="skip-link" href="#main-content" onClick=${skip}>${t("shell.skip_link")}</a>
    <header class="topbar">
      <div class="menu-only">
        <button type="button" class="tool-btn" ref=${menuButton} aria-expanded=${drawerOpen ? "true" : "false"} aria-controls="sidebar"
          ...${helpFor("shell.menu")} onClick=${toggleDrawer}><span class="burger" aria-hidden="true"></span><span class="tool-label">${t("shell.menu")}</span></button>
        <${Help} topic="shell.menu" compact=${true} />
      </div>
      <h1>Multi-Agent</h1>
      ${label && html`<span class="badge instance" title=${label}>${label}</span><${Help} topic="shell.instance_label" entry=${labelHelpEntry} compact=${true} />`}
      ${mock && html`<span class="badge mock" title=${t("shell.mock_title")}>${t("shell.mock_badge")}</span>`}
      ${simple && narrow && html`<${TopPending} />`}
      ${simple && !searchInSide && html`<div class="panel-tool top-search"><button type="button" class="tool-btn top-search-btn" aria-label=${t("shell.search_icon")}
        aria-keyshortcuts="Control+K" ...${helpFor("shell.search", { scope: "top" })} onClick=${() => requestPalette()}><${Icon} name="search" /></button>
        <${Help} topic="shell.search" scope="top" compact=${true} /></div>`}
      <button type="button" class="tool-btn side-hide" ref=${sideHideButton} data-help-exempt="navigation" aria-keyshortcuts="Control+B" title=${t("shell.hide_sidebar") + " (Ctrl+B)"}
        aria-label=${t("shell.hide_sidebar")} onClick=${() => toggleSide(true)}><span aria-hidden="true">«</span></button>
      ${hasSubject && html`<div class="panel-tool panel-only"><button type="button" class="tool-btn" ref=${panelButton} aria-expanded=${panelOpen ? "true" : "false"} aria-controls="right-panel"
        ...${helpFor("shell.panel", { scope: "top" })} onClick=${togglePanel}><${Icon} name="panel" /><span class="tool-label">${t("shell.panel")}</span>${!panelOpen && contextDot && html`<span class="context-dot" aria-hidden="true"></span><span class="sr-only">${t("shell.panel_has_content")}</span>`}</button>
        <${Help} topic="shell.panel" scope="top" compact=${true} /></div>`}
    </header>
    ${sideGone && html`<button type="button" class="edge-tab edge-side" ref=${edgeSideButton} data-help-exempt="navigation" aria-keyshortcuts="Control+B"
      title=${t("shell.show_sidebar") + " (Ctrl+B)"} aria-label=${t("shell.show_sidebar")} onClick=${() => toggleSide(false)}><span aria-hidden="true">»</span></button>`}
    <div class="scrim" hidden=${!drawerOpen} onClick=${() => closeDrawer(true)}></div>
    <div class="scrim panel-scrim" hidden=${!overlay} onClick=${() => closePanelOverlay(true)}></div>
    <nav id="sidebar" class="sidebar" aria-label=${t("shell.nav_label")} ref=${sidebarBox} inert=${sideGone} onClick=${onSidebarClick}>
      ${sidebar}
      ${simple ? html`<div class="side-footer" data-mode="simple">
        <div class="side-footer-row">
          ${limitsSlot}
          ${customizeTool}
          <${HelpMenu} helpOn=${helpOn} onToggleHelp=${toggleHelp} />
        </div>
        ${connection}
      </div>` : html`<div class="side-footer">
        ${limitsSlot}
        <span class=${"side-connection " + status} role="status" aria-live="polite"><span class="side-connection-dot" aria-hidden="true"></span>${statusText}</span>
        <div class="side-footer-tools">
        ${customizeTool}
        <div class="panel-tool help-tool">
          <button type="button" class="tool-btn" aria-pressed=${helpOn ? "true" : "false"}
            ...${helpFor("shell.help_mode")} onClick=${toggleHelp}><${Icon} name="help" />${t("shell.help")}</button>
          <${Help} topic="shell.help_mode" compact=${true} />
        </div>
        <!-- GUI4-T06: «Guía rápida» row; the dialog itself is mounted at the end of the app, outside the sidebar -->
        <div class="panel-tool guide-tool">
          <button type="button" class="tool-btn" aria-haspopup="dialog"
            ...${helpFor("shell.quick_guide")} onClick=${() => requestQuickGuide()}><${Icon} name="help" />${t("quick_guide.open")}</button>
          <${Help} topic="shell.quick_guide" compact=${true} />
        </div>
        </div>
      </div>`}
    </nav>
    <main id="main-content" class="content" tabindex="-1" ref=${mainBox} inert=${drawerOpen || overlay}>
      ${hasSubject && html`<div class="content-toolbar"><div class="panel-tool">
        <button type="button" class="tool-btn" aria-expanded=${panelOpen ? "true" : "false"} aria-controls="right-panel"
          ...${helpFor("shell.panel")} onClick=${togglePanel}><${Icon} name="panel" />${t("shell.panel")}${!panelOpen && contextDot && html`<span class="context-dot" aria-hidden="true"></span><span class="sr-only">${t("shell.panel_has_content")}</span>`}</button>
        <${Help} topic="shell.panel" compact=${true} />
      </div></div>`}
      ${children}
    </main>
    <aside id="right-panel" class="rightpanel" aria-label=${t("shell.panel_aria")} tabindex="-1" ref=${panelBox} hidden=${!panelShown} inert=${drawerOpen}>${panel}</aside>
    ${!narrow && !sideGone && html`<${ResizeHandle} kind="side" width=${sideWidth} min=${PANES.side.min} max=${PANES.side.max} edge="right"
      measure=${measureWidth("side")} keyWidth=${sideKeyWidth} onPreview=${previewWidth("side")} onCommit=${(px) => commitWidth("side", px)} onReset=${() => resetWidth("side")} />`}
    ${!narrow && panelShown && html`<${ResizeHandle} kind="panel" width=${panelWidth} min=${PANES.panel.min} max=${PANES.panel.max} edge="left"
      measure=${measureWidth("panel")} keyWidth=${panelKeyWidth} onPreview=${previewWidth("panel")} onCommit=${(px) => commitWidth("panel", px)} onReset=${() => resetWidth("panel")} />`}
    <!-- GUI4-T06 -->
    <${QuickGuide} />
  </div>`;
}
