# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T37: help hints and the «＋» menu no longer pile up (Node, no TestClient)."""
from __future__ import annotations

import json

from multiagent.gui import STATIC_DIR
from tests.test_gui3_new_session_box import JS, needs_node, run_node
from tests.test_gui9_hover_hint import HELP, scenario
from tests.test_gui9_launch import DOM_PRELUDE


@needs_node
def test_placement_inside_a_popup_goes_right_then_left_then_nowhere():
    out = run_node(f"""
      import {{ placeHint }} from {json.dumps(HELP.as_uri())};
      const size = {{ width: 200, height: 60 }}, viewport = {{ width: 1280, height: 800 }};
      const at = (left, right) => placeHint({{ left, right, top: 300, bottom: 340 }}, size, viewport, 8, true);
      console.log(JSON.stringify({{
        right: at(100, 300).side,
        left: at(1000, 1270).side,
        none: at(50, 1250).side,
        outside: placeHint({{ left: 100, right: 300, top: 300, bottom: 340 }}, size, viewport).side,
      }}));
    """)
    assert out == {"right": "right", "left": "left", "none": "none", "outside": "bottom"}


@needs_node
def test_hover_in_a_popup_opens_to_the_side_and_never_above_or_below():
    out = scenario("""
      const d = build();
      const inside = d.makeControl({ inPopup: true });
      d.docListeners.pointerover.f({ pointerType: "mouse", target: inside });
      d.advance(400);
      const side = [...d.pop().classes].filter((c) => c.startsWith("hint-"));
      const e = build();
      const plain = e.makeControl();
      e.docListeners.pointerover.f({ pointerType: "mouse", target: plain });
      e.advance(400);
      console.log(JSON.stringify({ side, plain: [...e.pop().classes].filter((c) => c.startsWith("hint-")) }));
    """)
    assert out == {"side": ["hint-right"], "plain": ["hint-bottom"]}


@needs_node
def test_a_control_in_a_popup_with_no_room_at_either_side_shows_no_hint():
    out = scenario("""
      const d = build();
      const inside = d.makeControl({ inPopup: true, getBoundingClientRect: () => ({ left: 50, right: 1250, top: 10, bottom: 40 }) });
      d.docListeners.pointerover.f({ pointerType: "mouse", target: inside });
      d.advance(400);
      console.log(JSON.stringify({ shown: Boolean(d.pop() && !d.pop().hidden) }));
    """)
    assert out == {"shown": False}


@needs_node
def test_a_control_with_its_own_title_gets_no_hover_hint_but_keyboard_focus_still_opens_it():
    out = scenario("""
      const d = build({ focusVisible: true });
      const titled = d.makeControl({ title: "/some/folder" });
      d.docListeners.pointerover.f({ pointerType: "mouse", target: titled });
      d.advance(1000);
      const hover = Boolean(d.pop() && !d.pop().hidden);
      d.docListeners.focusin.f({ target: titled });
      const focus = Boolean(d.pop() && !d.pop().hidden);
      const e = build();
      const blank = e.makeControl({ title: "  " });
      e.docListeners.pointerover.f({ pointerType: "mouse", target: blank });
      e.advance(400);
      console.log(JSON.stringify({ hover, focus, blankTitleHover: Boolean(e.pop() && !e.pop().hidden) }));
    """)
    assert out == {"hover": False, "focus": True, "blankTitleHover": True}


@needs_node
def test_hovering_a_text_box_for_a_second_shows_no_hint_but_a_button_beside_it_does():
    out = scenario("""
      const d = build();
      const box = d.makeControl({ localName: "textarea" });
      d.docListeners.pointerover.f({ pointerType: "mouse", target: box });
      d.advance(1000);
      const text = Boolean(d.pop() && !d.pop().hidden);
      const button = d.makeControl({ localName: "button" });
      d.docListeners.pointerdown.f({ pointerType: "touch", target: button });
      d.advance(500);
      console.log(JSON.stringify({ text, touchButton: Boolean(d.pop() && !d.pop().hidden) }));
    """)
    assert out == {"text": False, "touchButton": True}


def test_the_hover_comment_no_longer_says_hover_opens_over_text_inputs():
    source = (JS / "help.js").read_text(encoding="utf-8")
    assert "mouse hover and touch long-press still open it" not in source


def _menu_script(steps: str) -> str:
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    return (DOM_PRELUDE + r"""
      const docListeners = new Map();
      document.addEventListener = (type, callback) => { docListeners.set(type, callback); };
      document.removeEventListener = (type) => { docListeners.delete(type); };
      globalThis.FakeNodeContains = true;
      const proto = Object.getPrototypeOf(document.createElement("div"));
      proto.contains = function (node) { for (let n = node; n; n = n.parentNode) if (n === this) return true; return false; };
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      globalThis.fetch = async (path) => {
        if (path === "/gui/api/offices") return reply({ offices: [{ id: "bakery", name: "Bakery" }] });
        if (path === "/gui/api/bundles") return reply([{ name: "general" }]);
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path === "/gui/api/connections") return reply({ connections: [] });
        if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
        if (path.startsWith("/gui/api/runs")) return reply([]);
        throw new Error("Unexpected fake API request: " + path);
      };
      setCurrentMode("advanced");
      location._hash = "#new";
      const root = document.createElement("div");
      render(html`<${NewSession} token="fake" mock=${true} />`, root);
      await waitUntil(() => Boolean(allElements(root).find((node) => hasClass(node, "ns-plus"))), 5000, "plus button");
      const plus = allElements(root).find((node) => hasClass(node, "ns-plus"));
      const box = allElements(root).find((node) => node.id === "ns-composer-input");
      const wrap = allElements(root).find((node) => hasClass(node, "ns-plus-wrap"));
      const menus = () => allElements(root).filter((node) => hasClass(node, "ns-plus-menu")).length;
      const open = async () => {
        plus.emit("click", { target: plus });
        await waitUntil(() => menus() === 1, 5000, "plus menu");
      };
      const closed = async (label) => { await waitUntil(() => menus() === 0, 5000, label); return true; };
      const settle = () => new Promise((resolve) => setTimeout(resolve, 60));
      const results = {};
    """ + steps + r"""
      console.log(JSON.stringify(results));
    """).replace("__PREACT__", preact).replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri())) \
        .replace("__GUI_MODE__", json.dumps((JS / "gui-mode.js").as_uri()))


@needs_node
def test_plus_menu_closes_on_a_press_outside_but_not_inside_or_on_its_button():
    out = run_node(_menu_script(r"""
      await open();
      const menu = allElements(root).find((node) => hasClass(node, "ns-plus-menu"));
      const option = allElements(menu).find((node) => node.localName === "button");
      await waitUntil(() => docListeners.has("pointerdown"), 5000, "outside listener");
      docListeners.get("pointerdown")({ target: option });
      docListeners.get("pointerdown")({ target: plus });
      await settle();
      results.stayedOpen = menus() === 1;
      docListeners.get("pointerdown")({ target: box });
      results.closedByPress = await closed("press outside");
      await waitUntil(() => !docListeners.has("pointerdown"), 5000, "listener removed");
      results.listenerRemoved = true;
    """))
    assert out == {"stayedOpen": True, "closedByPress": True, "listenerRemoved": True}


@needs_node
def test_plus_menu_closes_when_typing_and_the_letter_stays_in_the_box():
    out = run_node(_menu_script(r"""
      await open();
      box.value = "a";
      box.emit("input", { target: box, currentTarget: box });
      results.closedByTyping = await closed("typing");
      await waitUntil(() => box.value === "a", 5000, "letter");
      results.value = box.value;
    """))
    assert out == {"closedByTyping": True, "value": "a"}


@needs_node
def test_plus_menu_closes_on_focusout_to_the_outside_only():
    out = run_node(_menu_script(r"""
      await open();
      const menu = allElements(root).find((node) => hasClass(node, "ns-plus-menu"));
      const option = allElements(menu).find((node) => node.localName === "button");
      wrap.emit("focusout", { target: option, relatedTarget: option });
      wrap.emit("focusout", { target: option, relatedTarget: null });
      await settle();
      results.stayedOpen = menus() === 1;
      wrap.emit("focusout", { target: option, relatedTarget: box });
      results.closedByFocusout = await closed("focusout");
    """))
    assert out == {"stayedOpen": True, "closedByFocusout": True}


@needs_node
def test_escape_still_closes_the_plus_menu_and_returns_the_focus_to_it():
    out = run_node(_menu_script(r"""
      let focused = 0;
      plus.focus = () => { focused += 1; };
      await open();
      plus.emit("keydown", { key: "Escape", bubbles: true });
      results.closed = await closed("escape");
      results.focused = focused;
    """))
    assert out == {"closed": True, "focused": 1}


def test_source_registers_the_three_closing_paths_next_to_the_menu():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    assert 'document.addEventListener("pointerdown", outside)' in source[source.index("GUI5-T37"):]
    assert "onfocusout=" in source and "setMenuOpen(false); onTask(event.target.value)" in source
    assert 'ref=${menuBox} role="group"' in source
