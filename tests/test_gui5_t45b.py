# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T45b: the composer's popovers stay usable at short windows now that the box sits at the foot of the chat."""
import json

from edge_gate import needs_edge
from tests.test_gui5_t36 import MEASURE, _coordinator_markup, _markup, _run_edge
from tests.test_gui9_launch import needs_node


@needs_node
@needs_edge
def test_the_composer_popovers_stay_inside_short_windows_in_edge(tmp_path):
    pages = tmp_path / "pages.json"
    pages.write_text(json.dumps({"coordinator": _coordinator_markup(), "wide": _markup(False), "phone": _markup(True)}),
                     encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(pages))}, "utf8"));
      for (const [width, height, page] of [[1280, 600, "wide"], [390, 700, "phone"]]) {{
        await resize(width, height);
        await load(`<main class="content">${{pages[page]}}</main>`, "#ns-executor-panel");
        cases.push({{ kind: "executor", width, height, ...(await evaluate({json.dumps(MEASURE)})) }});
        await resize(width, height);
        await load(`<main class="content">${{pages.coordinator}}</main>`, "#ns-auto-popover");
        cases.push({{ kind: "coordinator", width, height, ...(await evaluate(`(() => {{
          const pop = document.getElementById("ns-auto-popover");
          const search = pop.querySelector('input[type="search"]');
          pop.scrollTop = pop.scrollHeight;                      // scrolled to the end of the list
          const p = pop.getBoundingClientRect(), s = search.getBoundingClientRect();
          return {{ scrollable: pop.scrollHeight > pop.clientHeight, inside: p.top >= -0.5 && p.bottom <= innerHeight + 0.5,
            pinned: s.top >= p.top - 0.5 && s.bottom <= p.bottom + 0.5, offset: s.top - p.top, scrolled: pop.scrollTop,
            height: p.height,
            scroll: document.documentElement.scrollWidth - innerWidth }};
        }})()`)) }});
        await load(`<div class="app"><header class="topbar"><div class="live-menu"><button type="button">Live</button>
          <div class="shortcuts-list open" style="top: 56px"><button class="btn">One</button><button class="btn">Two</button></div></div></header></div>`,
          ".shortcuts-list");
        cases.push({{ kind: "live", width, height, ...(await evaluate(`(() => {{
          const m = document.querySelector(".shortcuts-list").getBoundingClientRect();
          return {{ left: m.left, right: m.right, bottom: m.bottom, scroll: document.documentElement.scrollWidth - innerWidth }};
        }})()`)) }});
      }}
    """
    cases = _run_edge(body, tmp_path)
    assert len(cases) == 6
    for case in cases:
        if case["kind"] == "executor":
            assert case["popInside"] is True and case["panelInside"] is True, case
            assert case["scroll"] <= 0 and case["popScroll"] <= 0, case
        elif case["kind"] == "coordinator":
            assert case["inside"] is True and case["pinned"] is True and case["scrollable"] is True, case
            assert case["scrolled"] >= 50 and case["offset"] <= 30, case   # it stays at the top edge after a real scroll
            assert case["height"] >= 100 and case["scroll"] <= 15, case
        else:
            assert case["left"] >= -0.5 and case["right"] <= case["width"] + 0.5 and case["bottom"] <= case["height"], case
            assert case["scroll"] <= 0, case
