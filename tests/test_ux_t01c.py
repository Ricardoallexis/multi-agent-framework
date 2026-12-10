# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T01c: on a phone, and with the narrow sidebar (below its 264 px default), simple mode has no magnifier in the top bar or in
the brand corner. «Search» is a row of the sidebar (the drawer on a phone) under «New session», with its «?» help, and it opens the
same Ctrl+K dialog. On a wide screen with the normal sidebar nothing changes. Advanced mode already has that row."""
from __future__ import annotations

import json
import shutil

import pytest

from edge_gate import needs_edge
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_ux_t01a import JS, MARKUP, NODE, _draw, run_node, run_scene

needs_node = pytest.mark.skipif(NODE is None or shutil.which("node") is None, reason="node is not installed")

SIDE_WIDTH = "multiagent.gui.side-width"
FACTS = r"""
  const probe = () => {
    const f = facts();
    const row = one("side-search");
    const names = controls(one("side-top")).map((node) => node.getAttribute("aria-label") || text(node));
    return { ...f, row: Boolean(row), rowHelp: row ? byClass("help-toggle", row).length : 0,
      rowHelpDescribed: row ? Boolean(one("side-search-btn", row).getAttribute("aria-describedby")) : false,
      rowKeys: row ? one("side-search-btn", row).getAttribute("aria-keyshortcuts") : null,
      topSearchBlock: Boolean(one("top-search")), names };
  };
"""


def _scene(steps: str, **kwargs) -> dict:
    return run_scene(_draw(kwargs.get("mode", "simple")) + FACTS + steps, **kwargs)


# --- the pure decision -------------------------------------------------------------------------------------------------------

@needs_node
def test_the_shell_moves_search_into_the_sidebar_only_on_a_phone_or_with_the_narrow_sidebar():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const c = (o) => m.searchInSideFor({ simple: true, narrow: false, sideGone: false, sideWidth: 264, ...o });
      console.log(JSON.stringify({
        wide: c({}), phone: c({ narrow: true }), min: c({ sideWidth: 220 }), step: c({ sideWidth: 248 }), max: c({ sideWidth: 340 }),
        hidden: c({ sideWidth: 220, sideGone: true }), phoneHidden: c({ narrow: true, sideGone: true }),
        advanced: c({ narrow: true, simple: false }), advancedMin: c({ sideWidth: 220, simple: false }),
        junk: c({ sideWidth: "x" }), crowded: c({ crowded: true }), crowdedHidden: c({ crowded: true, sideGone: true }),
      }));
    """)
    assert out == {"wide": False, "phone": True, "min": True, "step": True, "max": False, "hidden": False, "phoneHidden": True,
                   "advanced": False, "advancedMin": False, "junk": False, "crowded": True, "crowdedHidden": False}


# --- the DOM ------------------------------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_on_a_phone_the_top_bar_has_no_magnifier_and_the_drawer_has_the_search_row_under_new_session(lang):
    out = _scene("console.log(JSON.stringify(probe()));", lang=lang, narrow=True)
    assert out["search"] is None and out["topSearchBlock"] is False
    assert "search" not in out["topbar"]
    assert out["row"] is True and out["sideSearch"] is True
    label = "Search" if lang == "en" else "Buscar"
    assert out["names"][0].endswith(("New session", "Nueva sesión")) or "+" in out["names"][0]
    assert out["names"].index(next(n for n in out["names"] if n.startswith(label))) == 1   # right under «New session»
    assert out["rowKeys"] == "Control+K" and out["rowHelpDescribed"] is True
    assert out["rowHelp"] >= 1                                           # the row keeps its «?»


@needs_node
def test_the_search_row_is_a_native_button_and_opens_the_same_palette():
    out = _scene(r"""
  const button = one("side-search-btn");
  const native = button.localName === "button" && button.getAttribute("type") === "button";   // Enter and Space come with a native button
  click(button);
  await waitUntil(paletteOpen, 3000, "the palette");
  console.log(JSON.stringify({ native, open: paletteOpen() }));
""", narrow=True)
    assert out == {"native": True, "open": True}


@needs_node
def test_ctrl_k_still_opens_the_palette_on_a_phone():
    out = _scene(r"""
  document.dispatchEvent({ type: "keydown", key: "k", ctrlKey: true, metaKey: false, altKey: false, shiftKey: false,
    isComposing: false, target: document.body, preventDefault() { this.defaultPrevented = true; } });
  await waitUntil(paletteOpen, 3000, "the palette");
  console.log(JSON.stringify({ open: paletteOpen() }));
""", narrow=True)
    assert out == {"open": True}


@needs_node
def test_with_the_wide_screen_and_the_normal_sidebar_nothing_changes():
    out = _scene("console.log(JSON.stringify(probe()));")
    assert out["search"] is not None and out["topSearchBlock"] is True and "search" in out["topbar"]
    assert out["row"] is False and out["sideSearch"] is False
    assert out["search"]["keys"] == "Control+K" and out["search"]["described"] is True


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_with_the_narrow_sidebar_the_brand_corner_has_no_magnifier_and_the_row_is_in_the_sidebar(lang):
    out = _scene("console.log(JSON.stringify(probe()));", lang=lang, stored={SIDE_WIDTH: "220"})
    assert out["search"] is None and out["topSearchBlock"] is False and "search" not in out["topbar"]
    assert out["row"] is True and out["rowHelp"] >= 1 and out["rowHelpDescribed"] is True
    default = _scene("console.log(JSON.stringify(probe()));", lang=lang, stored={SIDE_WIDTH: "264"})
    assert default["topSearchBlock"] is True and default["row"] is False
    widest = _scene("console.log(JSON.stringify(probe()));", lang=lang, stored={SIDE_WIDTH: "340"})
    assert widest["topSearchBlock"] is True and widest["row"] is False


@needs_node
def test_the_row_follows_the_window_when_it_is_resized_and_the_mode_when_it_changes():
    out = _scene(r"""
  const o = {};
  o.wide = probe();
  setNarrow(true);
  draw("simple");
  await pause(80);
  o.phone = probe();
  setNarrow(false);
  draw("simple");
  await pause(80);
  o.back = probe();
  console.log(JSON.stringify({ wide: [o.wide.topSearchBlock, o.wide.row], phone: [o.phone.topSearchBlock, o.phone.row],
    back: [o.back.topSearchBlock, o.back.row] }));
""")
    assert out == {"wide": [True, False], "phone": [False, True], "back": [True, False]}


@needs_node
def test_advanced_mode_is_the_same_on_a_phone_and_on_a_wide_screen():
    for narrow in (False, True):
        out = _scene("console.log(JSON.stringify(probe()));", mode="advanced", narrow=narrow)
        assert out["topSearchBlock"] is False and out["search"] is None
        assert out["row"] is True and out["rowHelp"] >= 1               # the one row advanced mode always had, never two
        assert out["names"].count(next(n for n in out["names"] if n.startswith(("Search", "Buscar")))) == 1


# --- the geometry in Edge --------------------------------------------------------------------------------------------------------

ROW = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const row = document.querySelector(".side-search-btn");
  const side = document.getElementById("sidebar");
  const fresh = document.querySelector(".side-new-btn");
  const help = document.querySelector(".side-search .help-menu-btn, .side-search .help-toggle");
  const bar = document.querySelector(".topbar");
  const r = box(row), s = box(side), n = box(fresh);
  return { found: Boolean(row), height: r.height, inside: r.left >= s.left - 0.5 && r.right <= s.right + 0.5,
    below: r.top >= n.bottom - 0.5, visible: getComputedStyle(side).visibility, topSearch: Boolean(document.querySelector(".top-search")),
    helpVisible: Boolean(help) && help.getClientRects().length > 0,
    barScroll: bar.scrollWidth - bar.clientWidth, pageScroll: document.documentElement.scrollWidth - innerWidth };
})()"""


@needs_node
@needs_edge
def test_the_search_row_is_a_full_height_target_in_the_drawer_at_390_in_edge(tmp_path):
    pages = {}
    for lang in ("en", "es"):
        out = run_scene(_draw("simple") + MARKUP.replace("__NARROW__", "true"), lang=lang, pending=2, narrow=True)
        pages[lang] = out["html"]
    stored = tmp_path / "pages.json"
    stored.write_text(json.dumps(pages), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(stored))}, "utf8"));
      for (const name of Object.keys(pages)) {{
        await resize(390, 844);
        await load(pages[name], ".side-search-btn");
        cases.push({{ name, ...(await evaluate({json.dumps(ROW)})) }});
      }}
    """
    cases = _run_edge(body, tmp_path)
    assert len(cases) == 2
    for case in cases:
        assert case["found"] and case["visible"] == "visible" and case["topSearch"] is False, case
        assert case["height"] >= 44 and case["inside"] and case["below"], case
        assert case["barScroll"] <= 0 and case["pageScroll"] <= 0, case
