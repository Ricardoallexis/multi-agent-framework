// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Contextual help (GUI-T12). <Help topic="..."> shows a one-line hint and a "?" button that opens a short explanation
// (collapsed by default). The control it explains points at the hint with helpFor(topic), which gives it
// aria-describedby; the button has aria-expanded and aria-controls. Everything is plain text; the texts live in
// help-text.js (an extension keeps its own in extensions/<name>/help.js and registers them, see extensions.js).
// A control that deliberately has no help says why with data-help-exempt (see tests/test_gui_help.py).
import { html, useState } from "../vendor/htm-preact-standalone.module.js";
import { registeredHelp } from "./extensions.js";
import { currentMode } from "./gui-mode.js";
import { localizedHelp } from "./help-text.js";
import { t } from "./i18n.js";
import { readHelpMode } from "./shell-state.js";

const slug = (text) => String(text).replace(/[^A-Za-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
const baseId = (topic, scope) => "help-" + slug(topic) + (scope ? "-" + slug(scope) : "");

// id of the hint element of a topic (a repeated control passes a scope to keep the ids unique).
export const helpHintId = (topic, scope) => baseId(topic, scope) + "-hint";

// Attributes for the control a help entry explains: it is described by the hint (plus any other ids it already had).
export function helpFor(topic, { also = "", scope = "" } = {}) {
  return { "aria-describedby": [helpHintId(topic, scope), also].filter(Boolean).join(" ") };
}

// UX-T42: a topic may have a plain twin for simple mode, `<topic>_simple`. It is chosen here and nowhere else: who draws a control names its
// topic, and the ids are the ones of the topic in both modes.
const helpOf = (topic) => localizedHelp(topic) || registeredHelp(topic);
const helpOfMode = (topic) => (currentMode() === "simple" && helpOf(topic + "_simple")) || helpOf(topic);

// topic: key of HELP; entry: a full { title, hint, more } for helps built from data (workflow inputs, execution mode);
// hint: replaces the visible line; compact: only the "?" shows until it is opened (small buttons);
// scope: makes the ids unique when the same topic appears more than once on the page;
// always: the block stays visible when help mode is off (GUI3-T02), for the help of a screen title that does not follow the <h2>.
export function Help({ topic, entry = null, hint = null, compact = false, scope = "", always = false }) {
  const [open, setOpen] = useState(false);
  const data = entry || helpOfMode(topic);
  if (!data) return null;
  const id = baseId(topic, scope);
  const sentences = Array.isArray(data.more) ? data.more : [data.more];
  const close = (event) => {
    if (event.key !== "Escape" || !open) return;
    event.preventDefault(); // the session screen also goes back with Esc: this one only closes the help
    setOpen(false);
    const toggle = event.currentTarget.querySelector(".help-toggle");
    if (toggle) toggle.focus();
  };
  return html`<div class=${"help-block" + (always ? " help-always" : "") + (compact ? " compact" : "") + (open ? " open" : "")} onKeyDown=${close}>
    <div class="hint-row">
      <span id=${id + "-hint"} class="hint-text" data-hint-title=${data.title} hidden=${compact && !open}>${hint || data.hint}</span>
      <button type="button" class="help-toggle" aria-expanded=${open ? "true" : "false"} aria-controls=${id + "-more"}
        aria-label=${t("shell.more_information", { title: data.title })} title=${t("shell.what_is_this")} onClick=${() => setOpen(!open)}>?</button>
    </div>
    <div id=${id + "-more"} class="help-more" hidden=${!open}>${sentences.join(" ")}</div>
  </div>`;
}

// --- Hover hint (GUI4-T12) ------------------------------------------------------------------------------------------
// A document-level delegate (installed when this module loads, so main.js does not change): when the pointer rests on a control
// that helpFor() describes, or the control gets keyboard focus, or a finger holds it, a small hint (the topic title and its one-line
// hint) shows next to it. UX-T04: with help mode off it stays quiet except on a control that is an icon without text (isIconOnly),
// whose name is not on the screen; with help mode on every described control shows it. Esc closes it; the pointer can move onto it;
// touching it does not close it.
// The control keeps its aria-describedby; the pop is aria-hidden because that same text is already the control's description.
// The side is a class (hint-bottom, hint-top, hint-right, hint-left); the coordinates go through CSSOM (the CSP only blocks the inline attribute).
const HINT_ID = "hover-hint";
const HOVER_DELAY = 400;
const LEAVE_DELAY = 150;
const HOLD_DELAY = 500;
const GAP = 8;
const TEXT_INPUT_TYPES = new Set(["", "text", "search", "email", "url", "tel", "password", "number"]);

// Editable text controls match :focus-visible on every focus (including touch, click, and programmatic focus), and a hint over
// the box covers what the person is typing, so none of the pointer, touch or focus paths opens it there; the help of a text box
// stays on its compact «?» and in aria-describedby.
export function isTextInput(control) {
  if (!control) return false;
  if (control.isContentEditable === true) return true;
  const tag = String(control.localName || control.tagName || "").toLowerCase();
  if (tag === "textarea") return true;
  if (tag !== "input") return false;
  const rawType = (typeof control.getAttribute === "function" ? control.getAttribute("type") : "") || control.type || "";
  return TEXT_INPUT_TYPES.has(String(rawType).trim().toLowerCase());
}

// The hint element a control is described by (the first id of aria-describedby that is a help hint), or null.
export function hintSourceFor(control, doc = document) {
  const ids = String(control && control.getAttribute ? control.getAttribute("aria-describedby") || "" : "").split(/\s+/).filter(Boolean);
  for (const id of ids) {
    if (!id.endsWith("-hint")) continue;
    const source = doc.getElementById(id);
    if (source && source.classList && source.classList.contains("hint-text")) return source;
  }
  return null;
}

// Pure placement: where a pop of size {width,height} goes next to the control rect, inside the viewport {width,height}.
// Inside a popup (a menu, a popover, a dialog) the pop never goes above or below the control, because it would cover the next
// option: it goes right, then left, and if neither fits the side is "none" and no hint shows.
export const POPUP_SELECTOR = ".ns-plus-menu, .ns-auto-popover, .ns-folder-menu, [role=dialog], [role=menu], [role=listbox]";
export function placeHint(rect, size, viewport, gap = GAP, inPopup = false) {
  const fitsBelow = rect.bottom + gap + size.height <= viewport.height;
  const fitsAbove = rect.top - gap - size.height >= 0;
  const fitsRight = rect.right + gap + size.width <= viewport.width;
  const fitsLeft = rect.left - gap - size.width >= 0;
  if (inPopup) {
    const popupSide = fitsRight ? "right" : fitsLeft ? "left" : "none";
    if (popupSide === "none") return { side: "none", left: 0, top: 0 };
  }
  const side = inPopup ? (fitsRight ? "right" : "left")
    : fitsBelow ? "bottom" : fitsAbove ? "top" : fitsRight ? "right" : fitsLeft ? "left" : "bottom";
  const clamp = (value, max) => Math.max(0, Math.min(value, Math.max(0, max)));
  let left;
  let top;
  if (side === "bottom" || side === "top") {
    left = clamp(rect.left + (rect.right - rect.left) / 2 - size.width / 2, viewport.width - size.width);
    top = clamp(side === "bottom" ? rect.bottom + gap : rect.top - gap - size.height, viewport.height - size.height);
  } else {
    left = clamp(side === "right" ? rect.right + gap : rect.left - gap - size.width, viewport.width - size.width);
    top = clamp(rect.top + (rect.bottom - rect.top) / 2 - size.height / 2, viewport.height - size.height);
  }
  return { side, left: Math.round(left), top: Math.round(top) };
}

function hasOwnTitle(control) {
  return typeof control.getAttribute === "function" && Boolean(String(control.getAttribute("title") || "").trim());
}

// UX-T04 (the owner's decision 4): «an icon without text». The text a person reads on a control is its text without what only a
// screen reader gets (.sr-only) and without decoration (aria-hidden="true": an <svg> icon, or a glyph such as «＋» or «↑» whose
// name is the control's aria-label). A control is icon-only when it has an aria-label and no such text, or the class icon-only;
// a form field never is.
const FIELD_TAGS = new Set(["input", "select", "textarea"]);
const attributeOf = (node, name) => (node && typeof node.getAttribute === "function" ? node.getAttribute(name) : null);

function hasClassName(node, name) {
  if (node.classList && typeof node.classList.contains === "function") return node.classList.contains(name);
  return String(attributeOf(node, "class") || "").split(/\s+/).includes(name);
}

export function visibleText(node) {
  if (!node) return "";
  if (node.nodeType === 3) return String(node.data ?? node.textContent ?? "");
  if (node.nodeType !== undefined && node.nodeType !== 1) return "";
  if (!node.childNodes) return String(node.textContent || "");
  let text = "";
  for (const child of Array.from(node.childNodes)) {
    if (child.nodeType === 1 && (hasClassName(child, "sr-only") || attributeOf(child, "aria-hidden") === "true")) continue;
    text += visibleText(child);
  }
  return text;
}

export function isIconOnly(control) {
  if (!control) return false;
  const tag = String(control.localName || control.tagName || "").toLowerCase();
  if (FIELD_TAGS.has(tag) || isTextInput(control)) return false;
  if (!String(attributeOf(control, "aria-label") || "").trim()) return false;
  return hasClassName(control, "icon-only") || !visibleText(control).trim();
}

// Help mode as the screen shows it: data-help on the nearest ancestor that has it (the shell's .app, the same attribute app.css
// reads); without one, the person's stored choice.
export function helpModeOn(control) {
  const host = control && typeof control.closest === "function" ? control.closest("[data-help]") : null;
  const value = attributeOf(host, "data-help");
  if (value === "on" || value === "off") return value === "on";
  return readHelpMode();
}

export function installHoverHint(doc = document) {
  const win = doc.defaultView;
  if (!win || doc.__hoverHintInstalled) return;
  doc.__hoverHintInstalled = true;
  let pop = null;
  let showTimer = 0;
  let hideTimer = 0;
  let holdTimer = 0;
  let current = null;
  let overPop = false;

  const popup = () => {
    if (pop && pop.isConnected) return pop;
    pop = doc.createElement("div");
    pop.id = HINT_ID;
    pop.className = "hover-hint";
    pop.setAttribute("role", "tooltip");
    pop.setAttribute("aria-hidden", "true");
    pop.hidden = true;
    if (typeof pop.showPopover === "function") pop.setAttribute("popover", "manual"); // top layer: above a modal <dialog>
    pop.addEventListener("pointerenter", () => { overPop = true; win.clearTimeout(hideTimer); });
    pop.addEventListener("pointerleave", () => { overPop = false; scheduleHide(); });
    doc.body.appendChild(pop);
    return pop;
  };
  const controlOf = (node) => {
    const control = node && node.closest ? node.closest("[aria-describedby]") : null;
    return control && hintSourceFor(control, doc) ? control : null;
  };
  const hide = () => {
    win.clearTimeout(showTimer);
    win.clearTimeout(hideTimer);
    win.clearTimeout(holdTimer);
    current = null;
    overPop = false;
    if (pop) {
      pop.hidden = true;
      if (pop.hasAttribute && pop.hasAttribute("popover") && typeof pop.hidePopover === "function") {
        try { pop.hidePopover(); } catch (error) { /* it was not open */ }
      }
    }
  };
  const hideIfOrphan = () => { if (pop && !pop.hidden && current && !current.isConnected) hide(); };
  const show = (control) => {
    const source = hintSourceFor(control, doc);
    if (!source) return;
    win.clearTimeout(hideTimer);
    const text = (source.textContent || "").trim();
    const title = source.getAttribute("data-hint-title") || "";
    if (!text && !title) return;
    const el = popup();
    el.textContent = "";
    if (title) {
      const heading = doc.createElement("strong");
      heading.className = "hover-hint-title";
      heading.textContent = title;
      el.appendChild(heading);
    }
    if (text) {
      const line = doc.createElement("span");
      line.className = "hover-hint-text";
      line.textContent = text;
      el.appendChild(line);
    }
    current = control;
    el.hidden = false;
    if (el.hasAttribute && el.hasAttribute("popover") && typeof el.showPopover === "function") {
      try { if (!el.matches(":popover-open")) el.showPopover(); } catch (error) { /* the pop still shows without the top layer */ }
    }
    const rect = control.getBoundingClientRect();
    const box = el.getBoundingClientRect();
    const inPopup = typeof control.closest === "function" && Boolean(control.closest(POPUP_SELECTOR));
    const where = placeHint(rect, { width: box.width, height: box.height }, { width: win.innerWidth, height: win.innerHeight }, GAP, inPopup);
    if (where.side === "none") { hide(); return; }
    el.classList.remove("hint-top", "hint-bottom", "hint-left", "hint-right");
    el.classList.add("hint-" + where.side);
    el.style.setProperty("left", where.left + "px");
    el.style.setProperty("top", where.top + "px");
  };
  // UX-T04: read at the moment of the pointer, the focus or the finger, before a hint is scheduled; the same rule for all three.
  const quiet = (control) => !helpModeOn(control) && !isIconOnly(control);
  function scheduleHide() {
    win.clearTimeout(showTimer);
    win.clearTimeout(hideTimer);
    hideTimer = win.setTimeout(() => { if (!overPop) hide(); }, LEAVE_DELAY);
  }

  doc.addEventListener("pointerover", (event) => {
    if (event.pointerType === "touch") return;
    const control = controlOf(event.target);
    if (!control || isTextInput(control) || quiet(control)) return;
    if (control === current) { win.clearTimeout(hideTimer); return; }
    // A control with its own `title` already shows the browser's tooltip on hover: no second hint (the keyboard focus still opens it).
    if (hasOwnTitle(control)) return;
    win.clearTimeout(showTimer);
    showTimer = win.setTimeout(() => show(control), HOVER_DELAY);
  });
  doc.addEventListener("pointerout", (event) => {
    if (event.pointerType === "touch") return;
    const control = controlOf(event.target);
    if (!control) return;
    if (event.relatedTarget && control.contains && control.contains(event.relatedTarget)) return;
    scheduleHide();
  });
  doc.addEventListener("focusin", (event) => {
    const control = controlOf(event.target);
    if (!control || isTextInput(control) || quiet(control)) return;
    let visible = true;
    try { visible = control.matches(":focus-visible"); } catch (error) { visible = true; }
    if (visible) show(control);
  });
  doc.addEventListener("focusout", (event) => { if (controlOf(event.target)) scheduleHide(); });
  doc.addEventListener("pointerdown", (event) => {
    if (pop && !pop.hidden) {
      // a touch (or click) outside the hint and outside its control closes it; touching the hint itself does not
      const inside = (pop.contains && pop.contains(event.target)) || (current && current.contains && current.contains(event.target));
      if (!inside) hide();
    }
    if (event.pointerType !== "touch") return;
    const control = controlOf(event.target);
    if (!control || isTextInput(control) || quiet(control)) return;
    win.clearTimeout(holdTimer);
    holdTimer = win.setTimeout(() => show(control), HOLD_DELAY);
  });
  for (const type of ["pointerup", "pointercancel"]) doc.addEventListener(type, () => win.clearTimeout(holdTimer));
  doc.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || event.isComposing || !pop || pop.hidden) return;
    event.preventDefault();
    // Registered when this module loads, before the shell adds its own capture listener on the document, so stopping the
    // other listeners of the same phase keeps Esc from also closing the drawer or panel behind: it only closes the hint.
    event.stopImmediatePropagation();
    hide();
  }, true);
  win.addEventListener("hashchange", hide);
  if (typeof win.MutationObserver === "function" && doc.body) new win.MutationObserver(hideIfOrphan).observe(doc.body, { childList: true, subtree: true });
}

if (typeof document !== "undefined" && document.body) installHoverHint(document);
else if (typeof document !== "undefined" && typeof document.addEventListener === "function") document.addEventListener("DOMContentLoaded", () => installHoverHint(document), { once: true });
