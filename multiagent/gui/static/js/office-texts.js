// Copyright 2026 contributors
// SPDX-License-Identifier: Apache-2.0
// OFA-T26: the texts that a person adds to a request of an office. The server reads each file and gives back its text; the page keeps
// it in its memory, one list for each office, until the work starts. Never in the storage of the browser: after a reload they are
// chosen again. The words and the limits are in office-texts-model.js.
import { html, useEffect, useLayoutEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { apiPost } from "./api.js";
import { Help, helpFor } from "./help.js";
import { ACCEPT, problemText, refusedFile, refusedText, sizeText } from "./office-texts-model.js";
import { bytesToBase64 } from "./packages-model.js";
import { t } from "./i18n.js";

export const TEXTS_ID = "ns-texts";

const NONE = { items: [], problems: [], reading: 0, turn: 0 };
const kept = new Map();
const listeners = new Set();
const listOf = (officeId) => kept.get(officeId) || NONE;
const change = (officeId, values) => { kept.set(officeId, { ...listOf(officeId), ...values }); for (const tell of listeners) tell(); };

// One file after another, each against the ones that are already there. Those that cannot go are said, and the rest are added.
async function addFiles({ files, officeId, areaId, area, token }) {
  const { turn, reading } = listOf(officeId);
  const mine = () => listOf(officeId).turn === turn;           // the list was emptied meanwhile: what is read later is of nobody
  change(officeId, { problems: [], reading: reading + 1 });
  for (const file of files) {
    let refused = { reason: refusedFile(file, listOf(officeId).items) };
    try {
      if (!refused.reason) {
        const content = bytesToBase64(await file.arrayBuffer());
        const text = await apiPost("/gui/api/office-texts", token, { office: officeId, area: areaId || null, name: file.name, content_base64: content });
        if (!mine()) return;
        const { items } = listOf(officeId);
        refused = refusedText(text, items);
        if (!refused.reason) change(officeId, { items: [...items, text] });
      }
    } catch (error) {
      if (!mine()) return;
      refused = { count: error?.details?.count, reason: error?.details?.reason || "failed" };
    }
    if (refused.reason) change(officeId, { problems: [...listOf(officeId).problems, { ...refused, name: file.name, area }] });
  }
  change(officeId, { reading: listOf(officeId).reading - 1 });
}

// `refusal` is why no text of this area may go to an app, "" when it may. The same list is there after looking at another page.
export function useOfficeTexts({ officeId, areaId, area, refusal, token }) {
  const [, redraw] = useState(0);
  useEffect(() => { const tell = () => redraw((value) => value + 1); listeners.add(tell); return () => { listeners.delete(tell); }; }, []);
  const { items, problems, reading } = listOf(officeId);
  return {
    items, problems, reading: reading > 0,
    add: (files) => {
      if (!files.length) return;
      if (refusal) change(officeId, { problems: [{ reason: refusal, name: "", area }] });
      else addFiles({ files, officeId, areaId, area, token });
    },
    remove: (name) => change(officeId, { items: listOf(officeId).items.filter((item) => item.name !== name), problems: [] }),
    clear: () => { if (kept.has(officeId)) change(officeId, { ...NONE, turn: listOf(officeId).turn + 1 }); },
  };
}

// Inside the box, under the tag of the area: the picker of files, which «＋» opens, a name for each text with its button to take it
// out, how much of the room is used, and what could not be added.
export function OfficeTexts({ texts, disabled = false, pickerRef, onEmpty }) {
  const { items, problems, reading } = texts;
  const crosses = useRef(new Map());
  const next = useRef(null);
  useLayoutEffect(() => {                // the button that was used goes away: the focus goes to the one beside it, or to the box
    if (next.current === null) return;
    const button = crosses.current.get(next.current);
    next.current = null;
    if (button) button.focus?.(); else onEmpty();
  }, [items]);
  const remove = (index) => {
    next.current = (items[index + 1] || items[index - 1])?.name || "";
    texts.remove(items[index].name);
  };
  return html`
    <input type="file" hidden multiple accept=${ACCEPT} disabled=${disabled} ref=${pickerRef} aria-label=${t("new_session.office_texts_add")}
      ...${helpFor("chat.office_texts", { scope: "office-texts" })} onChange=${(event) => { const files = [...(event.currentTarget.files || [])]; event.currentTarget.value = ""; texts.add(files); }} />
    ${items.length > 0 && html`<div class="ns-chips" role="list" aria-label=${t("new_session.office_texts_list")}>
      ${items.map((item, index) => html`<div key=${item.name} class="ns-area-tag ns-text-tag" role="listitem">
        <span class="ns-area-tag-name">${item.name}</span>
        <button type="button" disabled=${disabled} aria-label=${t("new_session.office_texts_remove", { name: item.name })} title=${t("new_session.office_texts_remove", { name: item.name })}
          ref=${(node) => { if (node) crosses.current.set(item.name, node); else crosses.current.delete(item.name); }}
          ...${helpFor("chat.office_texts", { scope: "office-texts" })} onClick=${() => remove(index)}><span class="ns-area-tag-x" aria-hidden="true"></span></button></div>`)}
    </div>`}
    ${(items.length > 0 || reading || problems.length > 0) && html`<div id=${TEXTS_ID}>
      <p class="hint" role="status">${reading ? t("new_session.office_texts_reading") : items.length > 0 ? sizeText(items) : ""}</p>
      ${items.filter((item) => item.partial).map((item) => html`<p key=${item.name} class="hint">${t("new_session.office_texts_partial", { name: item.name })}</p>`)}
      ${problems.map((problem, index) => html`<p key=${index} class="field-error" role="alert">${problemText(problem)}</p>`)}
      ${items.length > 0 && html`<${Help} topic="chat.office_texts" compact=${true} scope="office-texts" />`}
    </div>`}`;
}
