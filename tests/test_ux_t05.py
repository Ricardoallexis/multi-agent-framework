# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T05: a five-step type scale and consistent simple-mode surfaces."""
from __future__ import annotations

import json
import re
import shutil

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t36 import _run_edge


APP = STATIC_DIR / "app.css"
PANELS = STATIC_DIR / "panels.css"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
SCALE = {"xs": "12px", "sm": "13px", "md": "15px", "lg": "18px", "xl": "24px"}


def primary_buttons(hash: str) -> str:
    """Return a browser expression counting visible, unmodified primary buttons in a view."""
    return f"""(() => {{
      const view = document.querySelector({json.dumps(hash)});
      if (!view) return 0;
      return [...view.querySelectorAll('.btn')].filter(el => {{
        const style = getComputedStyle(el);
        return style.display !== 'none' && style.visibility !== 'hidden' &&
          el.getClientRects().length > 0 &&
          !['secondary', 'text', 'danger', 'small'].some(name => el.classList.contains(name));
      }}).length;
    }})()"""


def test_five_step_scale_covers_every_explicit_font_size():
    css = APP.read_text(encoding="utf-8")
    panels = PANELS.read_text(encoding="utf-8")
    root = css.split(":root {", 1)[1].split("}", 1)[0]
    for name, value in SCALE.items():
        assert re.search(rf"--fs-{name}:\s*{value}\s*;", root)
    for sheet in (css, panels):
        declarations = re.findall(r"(?<![\w-])font-size\s*:\s*([^;{}]+)", sheet)
        assert declarations
        assert all(re.fullmatch(r"var\(--fs-(?:xs|sm|md|lg|xl)\)", value.strip()) for value in declarations)
        assert not re.search(r"font-size:\s*[0-9.]", sheet)
    assert "font: var(--fs-md)/1.5" in css


def test_shared_surfaces_rows_and_selects_have_the_required_css():
    css = APP.read_text(encoding="utf-8")
    for token in (".customize-block", ".pending-item", ".side-section", ".help-menu"):
        assert token in css
    assert "appearance: none" in css
    assert css.count("linear-gradient(") >= 2
    assert "@media (forced-colors: active)" in css
    assert "appearance: auto" in css


@needs_node
@needs_edge
def test_simple_views_targets_primary_buttons_and_select_arrows_in_edge(tmp_path):
    markup = """<div class=app><aside class=sidebar><div class=side><div class=views>
      <button class=btn>New chat</button><button class=secondary>Other</button></div>
      <a class=side-item aria-current=page href=#new>Current</a>
      <div class=side-section>History</div><div class=help-menu>Help</div></div></aside>
      <main class=content><section id=customize><div class=customize-block>
        <select><option>Language</option></select><button class='btn secondary'>Guide</button>
      </div></section><section id=pending><div class=pending-item>
        <select><option>Filter</option></select><a class='btn secondary small' href=#new>Review</a>
      </div></section></main></div>"""
    measure = f"""(() => {{
      const scopes = ['#customize', '#pending', '.sidebar'];
      const controls = [...document.querySelectorAll('#customize select, #pending select, #customize button, #pending a, .sidebar button, .sidebar .side-item')]
        .filter(el => el.getClientRects().length > 0);
      const selects = [...document.querySelectorAll('select')].map(el => {{
        const s = getComputedStyle(el); return {{ appearance: s.appearance, image: s.backgroundImage,
          width: el.getBoundingClientRect().width, height: el.getBoundingClientRect().height }};
      }});
      return {{ primary: scopes.map(scope => {primary_buttons('__SCOPE__')}),
        targetMin: Math.min(...controls.map(el => {{ const r = el.getBoundingClientRect(); return Math.min(r.width, r.height); }})),
        selects }};
    }})()"""
    # Use the public helper with each view selector.
    measure = measure.replace("scopes.map(scope => " + primary_buttons("__SCOPE__"),
                              "scopes.map(scope => " + primary_buttons("#customize").replace('"#customize"', 'scope'))
    body = f"""
      for (const [width, height] of [[1280, 800], [390, 844]]) {{
        await resize(width, height);
        await load({json.dumps(markup)}, '#pending');
        cases.push({{ width, ...(await evaluate({json.dumps(measure)})) }});
      }}
      await send('Emulation.setEmulatedMedia', {{features: [{{name: 'forced-colors', value: 'active'}}]}});
      cases.push({{ forcedColors: await evaluate(`(() => {{
        const style = getComputedStyle(document.querySelector('select'));
        return {{ appearance: style.appearance, image: style.backgroundImage }};
      }})()`) }});
    """
    cases = _run_edge(body, tmp_path)
    assert cases.pop()["forcedColors"] == {"appearance": "auto", "image": "none"}
    for case in cases:
        assert case["primary"] == ([0, 0, 1] if case["width"] == 1280 else [0, 0, 0])
        assert all(item["appearance"] == "none" and "linear-gradient" in item["image"] for item in case["selects"])
        if case["width"] == 390:
            assert case["targetMin"] >= 44


def test_inline_code_stays_close_to_its_old_12px_size():
    css = APP.read_text(encoding="utf-8")
    assert "code { font: var(--fs-sm) var(--mono);" in css
