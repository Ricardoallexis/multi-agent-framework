# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""RWD-T01: reference widths (360/390 px phone, 768 px tablet, desktop), unified breakpoints, and per-view checks.

Static checks use the ``rule`` and ``media`` helpers from ``tests/test_gui2_layout.py``. Node checks cover
``shell-state.js`` and Edge measures the rendered Shell top bar at phone and narrow desktop widths."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.gui_text import ui_text
from multiagent.gui import STATIC_DIR
from test_gui2_layout import media, rule

JS = STATIC_DIR / "js"
EXT = STATIC_DIR / "extensions"
NODE = shutil.which("node")

TABLET_QUERY = "(max-width: 899.98px)"
PHONE_QUERY = "(max-width: 599.98px)"
ALLOWED_WIDTH_QUERIES = {TABLET_QUERY, PHONE_QUERY}

CORE_SHEETS = [
    STATIC_DIR / "app.css",
    STATIC_DIR / "new-session.css",
    STATIC_DIR / "panels.css",
    STATIC_DIR / "agent-tree.css",
    STATIC_DIR / "subagents-panel.css",
]


def strip_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def all_sheets() -> list[Path]:
    return [*CORE_SHEETS, *sorted(EXT.glob("*/style.css"))]


def read_sheet(path: Path) -> str:
    return strip_comments(path.read_text(encoding="utf-8"))


def all_media(source: str, query: str) -> str:
    """Concatenate every ``@media <query>`` block in ``source`` using ``media`` from ``test_gui2_layout``."""
    parts: list[str] = []
    pos = 0
    needle = f"@media {query} {{"
    while True:
        idx = source.find(needle, pos)
        if idx < 0:
            break
        block = media(source[idx:], query)
        parts.append(block)
        pos = idx + len(needle) + len(block) + 1
    return "\n".join(parts)


# --- 1. Reference widths, unified breakpoints, fixed widths, overflow containers, targets, right panel -------------

def test_app_css_documents_reference_widths_and_unified_breakpoints():
    """Verify app.css documents 360/390 px, 768 px, and the two breakpoints, and all sheets use only those two cuts.

    Manual QA at 390 px and 768 px confirms the actual viewport transitions match the intended breakpoints."""
    raw = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    header = raw[:raw.index(":root")]
    for token in ("360", "390", "768", "899.98px", "599.98px"):
        assert token in header, f"app.css header comment missing {token}"

    for path in all_sheets():
        text = read_sheet(path)
        width_queries = [
            f"({cond.strip()})"
            for cond in re.findall(r"@media\s*\(([^)]*(?:width)[^)]*)\)\s*\{", text)
        ]
        unexpected = [q for q in width_queries if q not in ALLOWED_WIDTH_QUERIES]
        assert not unexpected, f"{path.relative_to(STATIC_DIR)} has non-unified breakpoints: {unexpected}"


def test_no_rule_fixes_width_or_min_width_above_360px_without_max_width_100():
    """Verify no CSS rule fixes a width/min-width > 360 px (or 22.5 rem) without ``max-width: 100%``.

    Manual QA at 390 px and 768 px confirms no dynamic text or unstyled element forces page-level horizontal scroll."""
    for path in all_sheets():
        text = read_sheet(path)
        for prelude, body in re.findall(r"([^{}]+)\{([^{}]*)\}", text):
            if prelude.strip().startswith("@"):
                continue
            has_cap = bool(re.search(r"max-width\s*:\s*100(?:%|vw)", body))
            for prop, val in re.findall(r"(?<![-\w])((?:min-)?width)\s*:\s*([^;]+)", body):
                clean = val.strip()
                if clean.startswith(("min(", "clamp(")):
                    continue
                px_match = re.fullmatch(r"(\d+(?:\.\d+)?)px", clean)
                rem_match = re.fullmatch(r"(\d+(?:\.\d+)?)rem", clean)
                px = float(px_match[1]) if px_match else (float(rem_match[1]) * 16 if rem_match else 0.0)
                assert px <= 360 or has_cap, f"{path.relative_to(STATIC_DIR)} {prelude.strip()}: {prop}: {clean} > 360px without max-width: 100%"
            for minmax_arg in re.findall(r"minmax\(\s*([^,)]+)", body):
                arg = minmax_arg.strip()
                if arg.startswith("min("):
                    continue
                px_match = re.fullmatch(r"(\d+(?:\.\d+)?)px", arg)
                rem_match = re.fullmatch(r"(\d+(?:\.\d+)?)rem", arg)
                px = float(px_match[1]) if px_match else (float(rem_match[1]) * 16 if rem_match else 0.0)
                assert px <= 360, f"{path.relative_to(STATIC_DIR)} {prelude.strip()}: minmax({arg}, ...) > 360px"


def test_every_table_and_pre_in_views_has_overflow_x_auto_container():
    """Verify every ``<table>`` and ``<pre>`` rendered by the GUI views has an ``overflow-x: auto`` container or rule.

    Manual QA at 390 px and 768 px confirms wide tables and long JSON/diff blocks scroll locally without widening the page."""
    app = read_sheet(STATIC_DIR / "app.css")
    table_wrap = rule(app, ".usage-table-wrap")
    assert "overflow-x: auto" in table_wrap and "max-width: 100%" in table_wrap and "min-width: 0" in table_wrap
    pre_rule = rule(app, "pre")
    assert "overflow-x: auto" in pre_rule and "max-width: 100%" in pre_rule
    pre_kinds = rule(app, "pre.data")
    assert "overflow-x: auto" in pre_kinds and "max-width: 100%" in pre_kinds
    # pre.json (used by external-output.js) shares the same selector list as pre.data and pre.prompt.
    assert "overflow-x: auto" in rule(app, "pre.json") and "overflow-x: auto" in rule(app, "pre.prompt")

    for js_file in sorted([*JS.rglob("*.js"), *EXT.rglob("*.js")]):
        src = js_file.read_text(encoding="utf-8")
        for match in re.finditer(r"<table\b([^>]*)>", src):
            before = src[max(0, match.start() - 120):match.start()]
            assert 'class="usage-table-wrap"' in before, f"{js_file.name}: <table> not wrapped in .usage-table-wrap"
        for match in re.finditer(r"<pre\b([^>]*)>", src):
            attrs = match[1]
            cls = re.search(r'class="([^"]+)"', attrs)
            if cls and cls[1] not in {"data", "prompt", "json"}:
                # Any other <pre> class (e.g. CHT-T02's .thread-output) needs its own rule that scrolls inside itself.
                own = [body for sheet in CORE_SHEETS for body in re.findall(
                    r"(?:^|[},])\s*(?:pre)?\." + re.escape(cls[1]) + r"\s*(?:,[^{]*)?\{([^{}]*)\}", read_sheet(sheet))]
                assert any(re.search(r"overflow(?:-x)?:\s*auto", body) for body in own), \
                    f"{js_file.name}: <pre class='{cls[1]}'> has no rule with overflow auto"


def test_right_panel_starts_collapsed_under_phone_and_tablet_breakpoints():
    """Verify the right panel is hidden by default below 900 px (covering both tablet 768 px and phone 360/390 px).

    Manual QA at 390 px and 768 px confirms the panel starts collapsed on first visit and opens via the Contexto button."""
    app = read_sheet(STATIC_DIR / "app.css")
    tablet = all_media(app, TABLET_QUERY)
    assert "position: static" in rule(tablet, ".rightpanel")
    assert "display: none !important" in rule(app, "[hidden]")

    shell = ui_text((JS / "shell.js"))
    assert "readPanelOpen(defaultPanelOpen())" in shell
    assert "hidden=${!panelShown}" in shell

    state = ui_text((JS / "shell-state.js"))
    assert 'WIDE_QUERY = "(min-width: 900px)"' in state

    if NODE is not None:
        script = """
          const store = new Map();
          let width = 390;
          globalThis.window = {
            localStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) },
            matchMedia: (q) => ({ matches: q === "(min-width: 900px)" ? width >= 900 : width < 900 }),
          };
          const { defaultPanelOpen, readPanelOpen } = await import(%s);
          const out = {};
          for (const w of [360, 390, 768, 1200]) {
            width = w;
            out[w] = readPanelOpen(defaultPanelOpen());
          }
          console.log(JSON.stringify(out));
        """ % json.dumps((JS / "shell-state.js").as_uri())
        run = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                             encoding="utf-8", timeout=60)
        assert run.returncode == 0, run.stderr
        out = json.loads(run.stdout)
        # GUI3-T04: «Contexto» starts closed at every width; a stored choice to open it still wins.
        assert out == {"360": False, "390": False, "768": False, "1200": False}
        stored = script.replace("const out = {};", 'const out = {}; store.set("multiagent.gui.right-panel", "open");')
        run = subprocess.run([NODE, "--input-type=module", "-e", stored], capture_output=True, text=True,
                             encoding="utf-8", timeout=60)
        assert run.returncode == 0, run.stderr
        assert json.loads(run.stdout) == {"360": True, "390": True, "768": True, "1200": True}


def test_controls_and_shell_navigation_meet_target_height_and_wrap():
    """Verify touch-target height (--target: 44px) and wrapping of sidebar view buttons and inputs.

    Manual QA at 390 px and 768 px confirms tapped controls have >= 44 px height and sidebar buttons never overflow."""
    app = read_sheet(STATIC_DIR / "app.css")
    assert "--target: 44px" in rule(app, ":root")
    for sel in (".btn", ".tool-btn", ".views button", ".side-sessions-head button", ".side-item", ".run-list button", ".session-row",
                ".tab", 'input:not([type="checkbox"])'):
        assert "min-height: var(--target)" in rule(app, sel), sel
    targets = app[app.index('input:not([type="checkbox"])'):]
    for sel in ("select", "textarea"):
        assert "min-height: var(--target)" in rule(targets, sel), sel
    assert "flex-wrap: wrap" in rule(app, ".views")
    assert "min-width: 0" in rule(app, ".views button")


def test_desktop_topbar_fits_within_bar_height_and_document_disclosure_wraps():
    """Verify .topbar stays within --bar-h (56 px) so .topbar + .sidebar equals 100vh on desktop, and .document-disclosure wraps cleanly."""
    app = read_sheet(STATIC_DIR / "app.css")
    ns_css = read_sheet(STATIC_DIR / "new-session.css")
    bar_h = int(re.search(r"--bar-h:\s*(\d+)px", rule(app, ":root"))[1])
    target = int(re.search(r"--target:\s*(\d+)px", rule(app, ":root"))[1])
    for scope_name, scope_css in (("desktop", app), ("phone", all_media(app, PHONE_QUERY))):
        topbar = rule(scope_css, ".topbar")
        pad = re.search(r"padding:\s*(\d+)px", topbar)
        assert pad, f"{scope_name} .topbar missing vertical padding"
        # button min-height (--target = 44 px) + top/bottom padding + 1 px bottom border must not exceed --bar-h (56 px).
        assert target + 2 * int(pad[1]) + 1 <= bar_h, f"{scope_name} .topbar exceeds {bar_h}px"
    disclosure = rule(ns_css, ".document-disclosure")
    assert "flex-wrap: wrap" in disclosure and "display: flex" in disclosure
    source = rule(ns_css, ".document-disclosure > .document-source")
    assert "min-width: 0" in source and "max-width: 100%" in source
    # Advanced mode opens the source: open, it keeps the bubble's width (as a block did) and the "?" stays on its row.
    assert "flex: 1 1 0" in rule(ns_css, ".document-disclosure > .document-source[open]")


# --- 2. One static check per view in the specification -------------------------------------------------------------

def test_view_new_session_rwd():
    """Nueva sesión: one box, selectors, chat and classic create-run form adapt down to 360 px.

    Manual QA at 375 px, 390 px and 768 px: open #new and an office route; check the office selector and grouped choices
    wrap without horizontal scrolling, then step through workflow cards and routing selects."""
    ns_css = read_sheet(STATIC_DIR / "new-session.css")
    app = read_sheet(STATIC_DIR / "app.css")
    assert "min-width: 0" in rule(ns_css, ".ns")
    assert "minmax(min(100%, 15rem), 1fr)" in rule(ns_css, ".ns-cards")
    assert "min-width: 0" in rule(ns_css, ".ns-question")
    assert "min-width: 0" in rule(ns_css, ".ns-confirm")
    assert "min-width: 0" in rule(ns_css, ".ns-routing")
    assert "flex-wrap: wrap" in rule(ns_css, ".ns-box-controls")
    for selector in (".ns-box-select", ".ns-model-select"):
        assert "min-width: 0" in rule(ns_css, selector)
    assert "flex-wrap: wrap" in rule(ns_css, ".ns-route-chip") and "max-width: 100%" in rule(ns_css, ".ns-route-chip")
    phone = all_media(ns_css, PHONE_QUERY)
    for selector in (".ns-box-controls .ns-box-select", ".ns-box-controls .ns-model-select", ".ns-picker-slot"):
        assert "flex: 0 1 auto" in rule(phone, selector)
        assert "max-width: 100%" in rule(phone, selector)
    assert "flex-basis: calc(50% - 8px)" not in phone
    assert "width: 100%" in rule(phone, ".ns-route-chip")
    assert "max-width: 100%" in rule(phone, ".ns-route-chip select")
    office_select = rule(app, ".ns-office-select")
    assert "flex-wrap: wrap" in office_select and "min-width: 0" in office_select
    assert "min-height: var(--target)" in rule(app, ".ns-office-select select")
    assert "margin-bottom: 0" in rule(ns_css, ".ns-composer-context .ns-office-select")
    assert "bottom: calc(100% + 4px)" in rule(ns_css, ".ns-auto-popover")
    assert "bottom: calc(100% + 4px)" in rule(phone, ".ns-auto-popover")
    # GUI5-T03: from 600 px up the model popover hangs from the composer's left edge, not from the chip's right edge,
    # so at 600-900 px a chip near the left of the bar does not push it off screen.
    popover = rule(ns_css, ".ns-auto-popover")
    assert "left: 8px" in popover and "right: auto" in popover and "width: min(26rem, calc(100% - 16px))" in popover
    assert ".ns-model-select { position: relative; }" not in ns_css
    # The connect row (Claude Code) puts its status under its name, like every other row of the popover.
    assert "display: block" in rule(ns_css, ".ns-auto-connect small")
    office_phone = all_media(app, PHONE_QUERY)
    assert "width: 100%" in rule(office_phone, ".ns-office-workflow-list .ns-card")


def test_view_teams_rwd():
    """Equipos: team list table, version table, and Mermaid <pre> wrap or scroll inside their containers.

    Manual QA at 390 px and 768 px: open #teams and a team detail; verify table horizontal scroll and Mermaid block."""
    teams = ui_text((JS / "teams.js"))
    assert '<div class="usage-table-wrap"><table class="usage-table">' in teams
    assert '<pre class="data"' in teams
    app = read_sheet(STATIC_DIR / "app.css")
    assert "min-width: 0" in rule(app, ".usage-view")
    assert "min-width: 0" in rule(app, ".usage-comparison")


def test_view_plans_rwd():
    """Planes: proposal/task tables wrap in .usage-table-wrap, two-column fields stack on tablet, facts stack on phone.

    Manual QA at 390 px and 768 px: open #plans and a plan detail with 'Editar tareas' open."""
    plans = ui_text((JS / "plans.js"))
    assert plans.count('<div class="usage-table-wrap"><table class="usage-table">') == 2
    app = read_sheet(STATIC_DIR / "app.css")
    tablet = all_media(app, TABLET_QUERY)
    phone = all_media(app, PHONE_QUERY)
    assert "grid-template-columns: minmax(0, 1fr)" in rule(tablet, ".two")
    assert "grid-template-columns: minmax(0, 1fr)" in rule(phone, ".facts")
    assert "grid-template-columns: minmax(0, 1fr)" in rule(phone, ".history li")


def test_view_runs_list_and_detail_rwd():
    """Ejecuciones (lista y detalle): master-detail stacks under tablet cut, compare grids shrink, external JSON <pre> scrolls.

    Manual QA at 390 px and 768 px: open #runs, select a run with comparison diffs, technical events, and external output."""
    runs = ui_text((JS / "runs.js"))
    detail = ui_text((JS / "run-detail.js"))
    ext_out = ui_text((JS / "external-output.js"))
    assert 'class="runs"' in runs and 'class="runs-side"' in runs and 'class="runs-main"' in runs
    assert 'class="compare-values"' in detail and '<pre class="json">' in ext_out
    app = read_sheet(STATIC_DIR / "app.css")
    assert "min-width: 0" in rule(app, ".runs-side")
    assert "min-width: 0" in rule(app, ".runs-main")
    assert "min-width: 0" in rule(app, ".compare-values > div")
    assert "overflow-x: auto" in rule(app, "pre.json")
    tablet = all_media(app, TABLET_QUERY)
    assert "grid-template-columns: minmax(0, 1fr)" in rule(tablet, ".runs")
    assert "grid-template-columns: minmax(0, 1fr)" in rule(tablet, ".compare-values")


def test_view_results_evaluation_rwd():
    """Resultados (Evaluación): evaluation set, runs, and case comparison tables sit inside .usage-table-wrap.

    Manual QA at 390 px and 768 px: open #evaluation and an evaluation set detail."""
    evaluation = ui_text((JS / "evaluation.js"))
    assert evaluation.count('<div class="usage-table-wrap"><table class="usage-table">') == 3
    app = read_sheet(STATIC_DIR / "app.css")
    assert "min-width: 0" in rule(app, ".usage-table-wrap")
    assert "overflow-x: auto" in rule(app, ".usage-table-wrap")


def test_view_usage_rwd():
    """Uso: plan/cost grids use min(100%, 280px), token table scrolls, and refresh control goes full-width on phone.

    Manual QA at 390 px and 768 px: open #usage and switch between 'Planes', 'Global', and 'API y presupuesto'."""
    usage = ui_text((JS / "usage.js"))
    assert '<div class="usage-table-wrap"><table class="usage-table">' in usage
    app = read_sheet(STATIC_DIR / "app.css")
    assert "minmax(min(100%, 280px), 1fr)" in rule(app, ".usage-grid")
    phone = all_media(app, PHONE_QUERY)
    assert "width: 100%" in rule(phone, ".usage-refresh-control")
    assert "min-width: 0" in rule(phone, ".usage-refresh-control > .btn")


def test_view_sessions_rwd():
    """Sesiones: filter grid fits down to 360 px, session items wrap timestamps on phone, and <pre> blocks scroll.

    Manual QA at 390 px and 768 px: open #sessions, expand filters, and open a session with tool results."""
    sessions = ui_text((JS / "sessions.js"))
    items = ui_text((JS / "session-items.js"))
    assert 'class="filter-grid"' in sessions and '<pre class="data"' in items
    app = read_sheet(STATIC_DIR / "app.css")
    assert "minmax(min(100%, 190px), 1fr)" in rule(app, ".filter-grid")
    assert "min-width: 0" in rule(app, ".filter-grid > div")
    assert "min-height: var(--target)" in rule(app, ".session-row")
    phone = all_media(app, PHONE_QUERY)
    assert "padding: 12px" in rule(phone, ".content")
    assert "flex-basis: 100%" in rule(phone, ".item-head .when")


def test_view_work_map_rwd():
    """Mapa de trabajo: toolbar, tree indentation, and list depth offsets adapt under the phone breakpoint.

    Manual QA at 390 px and 768 px: open #map and verify toolbar controls and nested items fit without horizontal scroll."""
    app = read_sheet(STATIC_DIR / "app.css")
    assert "min-width: 0" in rule(app, ".work-map")
    assert "min-width: 0" in rule(app, ".wm-node")
    phone = all_media(app, PHONE_QUERY)
    assert "flex-basis: 100%" in rule(phone, ".wm-toolbar > label:first-child")
    assert "margin-left: 6px" in rule(phone, ".wm-children")


def test_view_agent_tree_rwd():
    """Árbol de agentes: columns wrap with min-width: 0 and facts stack below the phone breakpoint.

    Manual QA at 390 px and 768 px: open #tree/<session> and select a node."""
    at_css = read_sheet(STATIC_DIR / "agent-tree.css")
    assert "flex-wrap: wrap" in rule(at_css, ".at-columns")
    assert "min-width: 0" in rule(at_css, ".at-main") and "min-width: 0" in rule(at_css, ".at-detail")
    phone = all_media(at_css, PHONE_QUERY)
    assert "grid-template-columns: minmax(0, 1fr)" in rule(phone, ".at-facts")


def test_extensions_project_and_decisions_rwd():
    """Extensiones (Proyecto y Decisiones: continuity, document_alerts, task_waiting): unified phone cut and shrinkable boxes.

    Manual QA at 390 px and 768 px: open #project, #continuity, #document_alerts, and #task_waiting."""
    project = read_sheet(EXT / "project" / "style.css")
    continuity = read_sheet(EXT / "continuity" / "style.css")
    alerts = read_sheet(EXT / "document_alerts" / "style.css")
    waiting = read_sheet(EXT / "task_waiting" / "style.css")

    assert "min-width: 0" in rule(project, ".project-view")
    assert "grid-template-columns: minmax(0, 1fr)" in rule(all_media(project, PHONE_QUERY), ".project-facts")

    assert "min-width: 0" in rule(continuity, ".continuity-view")
    assert "flex-direction: column" in rule(all_media(continuity, PHONE_QUERY), ".continuity-actions")

    assert "min-width: 0" in rule(alerts, ".document-alerts-view")
    assert "padding: 8px" in rule(all_media(alerts, PHONE_QUERY), ".document-alerts-item")

    assert "min-width: 0" in rule(waiting, ".task-waiting-view")
    assert "grid-template-columns: minmax(0, 1fr)" in rule(waiting, ".task-waiting-details")


def test_view_offices_rwd():
    """Oficinas stays in one shrinkable column and wraps long names at 375 px and 390 px.

    Manual QA at both widths confirms the office actions, area and member rows do not create page-level horizontal scrolling."""
    offices = read_sheet(EXT / "offices" / "style.css")
    assert "min-width: 0" in rule(offices, ".offices-view")
    assert "grid-template-columns: minmax(0, 1fr)" in rule(offices, ".offices-list")
    assert "grid-template-columns: minmax(0, 1fr)" in rule(offices, ".offices-rows")
    assert "overflow-wrap: anywhere" in rule(offices, ".offices-row-main > *")
    assert "overflow-wrap: anywhere" in rule(offices, ".offices-title")
    assert "overflow-wrap: anywhere" in rule(offices, ".offices-meta")
    app = read_sheet(STATIC_DIR / "app.css")
    assert "min-width: 0" in rule(app, ".offices-session-action")
    assert "width: 100%" in rule(all_media(app, PHONE_QUERY), ".offices-session-action .btn")


def test_apps_key_names_break_at_underscores_without_changing_copied_text():
    """Apps y agentes: API setting names break only at underscores; manual QA covers 375, 390, and 768 px."""
    apps_css = read_sheet(EXT / "apps" / "style.css")
    apps_js = ui_text((EXT / "apps" / "index.js"))
    key_rule = rule(apps_css, ".apps-key-name")
    assert "word-break: normal" in key_rule and "overflow-wrap: normal" in key_rule
    assert 'return html`<span class="apps-key-name">${provider}_<wbr />API_<wbr />KEY</span>`' in apps_js
    assert "navigator.clipboard.writeText(text)" in apps_js
    # GUI5-T43: the key form replaced the copied «NAME=» line; copy blocks still copy the raw text
    # and only the shown text gets the underscore break points.
    assert '<pre class="data">${settingText(text)}</pre>' in apps_js


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_apps_key_setting_copy_value_is_exact():
    model = EXT / "apps" / "model.js"
    script = """
      import { buildAppsView } from %s;
      const { action } = buildAppsView({ connections: [{
        id: "gemini", kind: "model", key_configured: false, key_setting: "GEMINI_API_KEY",
        enabled: true, available: false, reason: "key_missing", missing_step: "key"
      }] }).models[0];
      console.log(JSON.stringify({ setting: action.setting, copied: `${action.setting}=` }));
    """ % json.dumps(model.as_uri())
    run = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {"setting": "GEMINI_API_KEY", "copied": "GEMINI_API_KEY="}


from edge_gate import EDGE, EDGE_CLOSE_JS, needs_edge
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@needs_node
@needs_edge
def test_topbar_keeps_multi_agent_on_one_line_and_fits_targets_at_phone_widths(tmp_path):
    """Measure the real Shell topbar at phone widths, at 768 px (tablet) and the minimum desktop sidebar width.

    GUI5-T28: no two touch targets overlap in any group, tablet included (help on/off, MOCK on/off)."""
    script = r"""
      import { spawn } from "node:child_process";
      import { existsSync, readFileSync } from "node:fs";
      import { createServer as createHttpServer } from "node:http";
      import { createServer as createNetServer } from "node:net";
      import { extname, resolve } from "node:path";

      const staticDir = resolve(process.argv[1]);
      const edge = process.argv[2];
      const profile = process.argv[3];
      const MIME = {
        ".html": "text/html; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".svg": "image/svg+xml",
        ".json": "application/json; charset=utf-8",
      };
      const freePort = () => new Promise((res) => {
        const s = createNetServer();
        s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); });
      });
      const httpServer = createHttpServer((req, res) => {
        const urlPath = (req.url || "/").split("?")[0];
        if (urlPath === "/test-shell.html") {
          res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
          res.end(`<!doctype html><html><head>
            <meta charset="utf-8">
            <meta name="viewport" content="width=device-width,initial-scale=1">
            <link rel="stylesheet" href="/gui/static/app.css">
            <link rel="stylesheet" href="/gui/static/panels.css">
          </head><body><div id="app"></div><script type="module">
            import { html, render } from "/gui/static/vendor/htm-preact-standalone.module.js";
            import { Shell } from "/gui/static/js/shell.js";
            import { setLanguage } from "/gui/static/js/i18n.js";
            import { setInstanceLabel } from "/gui/static/js/instance.js";
            import { writeHelpMode } from "/gui/static/js/shell-state.js";

            window.__mountShell = ({ lang = "es", help = true, label = "", mock = true, hasSubject = false, contextDot = true } = {}) => {
              setLanguage(lang);
              setInstanceLabel(label);
              writeHelpMode(help);
              render(html\`<\${Shell} status="connected" statusText="Connected" mock=\${mock} hasSubject=\${hasSubject} contextDot=\${contextDot}
                sidebar=\${html\`<div>side</div>\`} panel=\${html\`<div>panel</div>\`}><div>main</div><//>\`, document.getElementById("app"));
            };
            window.__ready = true;
          </script></body></html>`);
          return;
        }
        if (urlPath.startsWith("/gui/api/")) {
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ connections: [] }));
          return;
        }
        if (urlPath.startsWith("/gui/static/")) {
          const rel = urlPath.slice("/gui/static/".length);
          const full = resolve(staticDir, rel);
          if (full.startsWith(staticDir) && existsSync(full)) {
            // The files do not change during the run: Edge keeps them between cases, and each case still opens a new page.
            res.writeHead(200, { "Content-Type": MIME[extname(full)] || "application/octet-stream", "Cache-Control": "max-age=3600" });
            res.end(readFileSync(full));
            return;
          }
        }
        res.writeHead(404);
        res.end("not found");
      });

      const httpPort = await freePort();
      await new Promise((r) => httpServer.listen(httpPort, "127.0.0.1", r));
      const port = await freePort();
      const browser = spawn(edge, [
        "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
        `--remote-debugging-port=${port}`, "--remote-debugging-address=127.0.0.1",
        `--user-data-dir=${profile}`, "about:blank",
      ], { stdio: "ignore" });

      let ws;
      try {
        let version;
        for (let i = 0; i < 150 && !version; i++) {
          try { version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); }
          catch { await new Promise((resolve) => setTimeout(resolve, 100)); }
        }
        if (!version) throw new Error("Edge did not open its debugging port");
        const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json();
        ws = new WebSocket(target.webSocketDebuggerUrl);
        await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
        let next = 0;
        const pending = new Map();
        ws.onmessage = ({ data }) => {
          const message = JSON.parse(data);
          if (pending.has(message.id)) { pending.get(message.id)(message); pending.delete(message.id); }
        };
        const send = (method, params = {}) => new Promise((resolve) => {
          const id = ++next;
          pending.set(id, resolve);
          ws.send(JSON.stringify({ id, method, params }));
        }).then((message) => {
          if (message.error) throw new Error(`${method}: ${message.error.message}`);
          return message.result;
        });
        const evaluate = async (expression) => (await send("Runtime.evaluate",
          { expression, returnByValue: true, awaitPromise: true })).result.value;

        await send("Page.enable");
        await send("Runtime.enable");

        const measure = async ({ width, height, lang, help, label, mock = true, hasSubject, contextDot = true, openLabelHelp = false, openPanelHelp = false, sideWidth = null }) => {
          await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 600 });
          await send("Page.navigate", { url: `http://127.0.0.1:${httpPort}/test-shell.html` });
          for (let i = 0; i < 600; i++) {
            if (await evaluate(`Boolean(window.__ready)`)) break;
            await new Promise((resolve) => setTimeout(resolve, 50));
          }
          await evaluate(`window.__mountShell(${JSON.stringify({ lang, help, label, mock, hasSubject, contextDot })}); true`);
          if (openLabelHelp) {
            await evaluate(`document.querySelector(".topbar > .help-block .help-toggle")?.click(); true`);
          }
          if (openPanelHelp) {
            await evaluate(`document.querySelector(".topbar .panel-tool .help-toggle")?.click(); true`);
          }
          await new Promise((resolve) => setTimeout(resolve, 50));
          if (sideWidth !== null) {
            await evaluate(`document.querySelector(".app").style.setProperty("--side-w", ${JSON.stringify(`${sideWidth}px`)}); true`);
          }
          return evaluate(`(() => {
            const topbar = document.querySelector(".topbar");
            const h1 = topbar.querySelector("h1");
            const range = document.createRange();
            range.selectNodeContents(h1.firstChild);
            const h1Rects = range.getClientRects().length;
            const visibleChildren = [...topbar.children].filter((el) => getComputedStyle(el).display !== "none").map((el) => {
              const r = el.getBoundingClientRect();
              return { tag: el.tagName.toLowerCase(), cls: el.className, left: r.left, width: r.width, height: r.height, right: r.right };
            });
            const visibleButtons = [...topbar.querySelectorAll("button")].filter((btn) => {
              let cur = btn;
              while (cur) { if (getComputedStyle(cur).display === "none" || getComputedStyle(cur).visibility === "hidden") return false; cur = cur.parentElement; }
              return btn.getBoundingClientRect().width > 0;
            });
            const hitRect = (button) => {
              const r = button.getBoundingClientRect();
              const after = getComputedStyle(button, "::after");
              const hasAfter = after.content && after.content !== "none" && after.position === "absolute";
              const side = (value) => hasAfter ? Math.min(0, parseFloat(value) || 0) : 0;
              return { left: r.left + side(after.left), right: r.right - side(after.right),
                top: r.top + side(after.top), bottom: r.bottom - side(after.bottom) };
            };
            const buttons = visibleButtons.map((btn) => {
              const r = btn.getBoundingClientRect();
              const hit = hitRect(btn);
              return { cls: btn.className, w: r.width, h: r.height, hitW: hit.right - hit.left, hitH: hit.bottom - hit.top, hit };
            });
            const topbarRect = topbar.getBoundingClientRect();
            const badge = topbar.querySelector(".badge.instance");
            const menu = topbar.querySelector(".menu-only > button");
            const panel = topbar.querySelector(".panel-only > button");
            const overlaps = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
            const overlappingTargets = [];
            for (let i = 0; i < buttons.length; i++) for (let j = i + 1; j < buttons.length; j++) {
              if (overlaps(buttons[i].hit, buttons[j].hit)) overlappingTargets.push([buttons[i].cls, buttons[j].cls]);
            }
            const labelHelp = topbar.querySelector(".topbar > .help-block");
            const labelMore = labelHelp?.querySelector(".help-more");
            const moreRect = labelMore?.getBoundingClientRect();
            return {
              fits: document.documentElement.scrollWidth <= window.innerWidth,
              topbarFits: Math.max(...visibleChildren.map((c) => c.right)) <= topbarRect.right + 1,
              topbarHeight: topbarRect.height,
              topbarWidth: topbarRect.width,
              flexWrap: getComputedStyle(topbar).flexWrap,
              sideWidth: getComputedStyle(document.querySelector(".app")).getPropertyValue("--side-w").trim(),
              h1Rects,
              h1Unclipped: h1.scrollWidth <= h1.clientWidth,
              badgeWidth: badge?.getBoundingClientRect().width ?? null,
              badgeTitle: badge?.title ?? null,
              mockVisible: Boolean(topbar.querySelector(".badge.mock")),
              dotVisible: Boolean(panel?.querySelector(".context-dot")),
              sideHideRight: topbar.querySelector(".side-hide")?.getBoundingClientRect().right ?? null,
              topbarRight: topbarRect.right,
              menuText: menu?.textContent ?? null,
              panelText: panel?.textContent ?? null,
              menuHint: menu ? document.getElementById(menu.getAttribute("aria-describedby"))?.textContent ?? null : null,
              panelHint: panel ? document.getElementById(panel.getAttribute("aria-describedby"))?.textContent ?? null : null,
              menuLabelHidden: menu?.querySelector(".tool-label") ? getComputedStyle(menu.querySelector(".tool-label")).clipPath === "inset(50%)" : false,
              panelLabelHidden: panel?.querySelector(".tool-label") ? getComputedStyle(panel.querySelector(".tool-label")).clipPath === "inset(50%)" : false,
              overlappingTargets,
              labelHelpVisible: Boolean(moreRect && moreRect.width > 0 && moreRect.height > 0 && getComputedStyle(labelMore).visibility === "visible" && labelMore.textContent.includes(${JSON.stringify(longLabel)})),
              labelHintShown: Boolean(moreRect && moreRect.width > 0 && labelHelp.querySelector(".hint-text").textContent
                && labelMore.textContent.includes(labelHelp.querySelector(".hint-text").textContent)),
              panelHintShown: (() => {
                const hint = topbar.querySelector(".panel-tool .hint-text");
                if (!hint) return false;
                const r = hint.getBoundingClientRect();
                return r.width > 0 && r.height > 0 && getComputedStyle(hint).display !== "none" && hint.textContent.length > 0;
              })(),
              maxChildHeight: Math.max(...visibleChildren.map((c) => c.height)),
              minHitW: Math.min(...buttons.map((b) => b.hitW)),
              minHitH: Math.min(...buttons.map((b) => b.hitH)),
              visibleButtons: buttons.length,
              children: visibleChildren,
            };
          })()`);
        };

        const cases = {};
        const longLabel = "Forty character instance label for QA 01";
        for (const [width, height] of [[390, 844], [375, 812]]) {
          for (const lang of ["es", "en"]) {
            cases[`${width}_${lang}_home_help`] = await measure({ width, height, lang, help: true, label: longLabel, hasSubject: false });
            cases[`${width}_${lang}_home_help_open`] = await measure({ width, height, lang, help: true, label: longLabel, hasSubject: false, openLabelHelp: true });
            cases[`${width}_${lang}_home_no_help`] = await measure({ width, height, lang, help: false, label: longLabel, hasSubject: false });
            cases[`${width}_${lang}_thread_help_open_no_mock`] = await measure({ width, height, lang, help: true, mock: false, label: longLabel, hasSubject: true, openLabelHelp: true });
            cases[`${width}_${lang}_thread_help_no_label`] = await measure({ width, height, lang, help: true, label: "", hasSubject: true });
            cases[`${width}_${lang}_thread_help_label`] = await measure({ width, height, lang, help: true, label: longLabel, hasSubject: true });
            cases[`${width}_${lang}_thread_no_help_short`] = await measure({ width, height, lang, help: false, label: "QA", hasSubject: true });
            cases[`${width}_${lang}_thread_no_help_label`] = await measure({ width, height, lang, help: false, label: longLabel, hasSubject: true });
            for (const help of [true, false]) for (const mock of [true, false]) {
              cases[`${width}_${lang}_targets_${help ? "help" : "no_help"}_${mock ? "mock" : "no_mock"}`] =
                await measure({ width, height, lang, help, mock, label: longLabel, hasSubject: true });
            }
          }
        }
        for (const sideWidth of [220, 264, 340]) {
          for (const lang of ["es", "en"]) {
            for (const help of [true, false]) {
              for (const hasSubject of [true, false]) {
                cases[`1280_${sideWidth}_${lang}_${help ? "help" : "no_help"}_${hasSubject ? "thread" : "home"}`] =
                  await measure({ width: 1280, height: 800, lang, help, label: longLabel, hasSubject, sideWidth });
                for (const mock of [true, false]) {
                  cases[`1280_${sideWidth}_${lang}_targets_${help ? "help" : "no_help"}_${hasSubject ? "thread" : "home"}_${mock ? "mock" : "no_mock"}`] =
                    await measure({ width: 1280, height: 800, lang, help, mock, label: longLabel, hasSubject, sideWidth });
                }
              }
            }
          }
        }
        for (const lang of ["es", "en"]) {
          cases[`1280_220_${lang}_label_help_open`] = await measure({ width: 1280, height: 800, lang, help: true, label: longLabel, hasSubject: true, sideWidth: 220, openLabelHelp: true });
          for (const sideWidth of [220, 264, 340]) {
            cases[`1280_${sideWidth}_${lang}_label_help_open_no_mock`] = await measure({ width: 1280, height: 800, lang, help: true, mock: false, label: longLabel, hasSubject: true, sideWidth, openLabelHelp: true });
          }
        }
        const tablet = {};
        for (const lang of ["es", "en"]) {
          tablet[`768_${lang}_context_help_open`] = await measure({ width: 768, height: 1024, lang, help: true, label: longLabel, hasSubject: true, openPanelHelp: true });
          tablet[`768_${lang}_label_help_open_no_mock`] = await measure({ width: 768, height: 1024, lang, help: true, mock: false, label: longLabel, hasSubject: true, openLabelHelp: true });
          for (const help of [true, false]) for (const mock of [true, false]) {
            tablet[`768_${lang}_targets_${help ? "help" : "no_help"}_${mock ? "mock" : "no_mock"}`] =
              await measure({ width: 768, height: 1024, lang, help, mock, label: longLabel, hasSubject: true });
          }
        }
        const interactions = {};
        for (const lang of ["es", "en"]) {
          for (const contextDot of [true, false]) {
            await measure({ width: 375, height: 812, lang, help: true, label: longLabel, hasSubject: true, contextDot });
            const key = `${lang}_${contextDot ? "dot" : "no_dot"}`;
            const menuBefore = await evaluate(`(() => {
              const button = document.querySelector(".menu-only > button");
              return { label: button.textContent, described: Boolean(document.getElementById(button.getAttribute("aria-describedby"))) };
            })()`);
            await evaluate(`document.querySelector(".menu-only > button").click(); true`);
            await new Promise((resolve) => setTimeout(resolve, 50));
            const menuOpened = await evaluate(`document.querySelector(".menu-only > button").getAttribute("aria-expanded") === "true" && document.querySelector(".app").getAttribute("data-drawer") === "open"`);
            await evaluate(`document.querySelector(".menu-only > button").click(); true`);
            await new Promise((resolve) => setTimeout(resolve, 50));
            await evaluate(`document.querySelector(".panel-only > button").focus(); true`);
            await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r", unmodifiedText: "\r", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
            await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
            await new Promise((resolve) => setTimeout(resolve, 50));
            const panelState = await evaluate(`(() => ({ expanded: document.querySelector(".panel-only > button").getAttribute("aria-expanded"), dataPanel: document.querySelector(".app").getAttribute("data-panel"), focused: document.activeElement === document.querySelector(".panel-only > button"), drawer: document.querySelector(".app").getAttribute("data-drawer") }))()`);
            const panelOpened = panelState.expanded === "true" && panelState.dataPanel === "open";
            const panelText = await evaluate(`document.querySelector(".panel-only > button").textContent`);
            await evaluate(`document.querySelector(".panel-only > button").click(); true`);
            await new Promise((resolve) => setTimeout(resolve, 50));
            await evaluate(`document.querySelector(".menu-only > button").focus(); true`);
            await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r", unmodifiedText: "\r", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
            await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
            await new Promise((resolve) => setTimeout(resolve, 50));
            const menuOpenedByKey = await evaluate(`document.querySelector(".menu-only > button").getAttribute("aria-expanded") === "true"`);
            await evaluate(`document.querySelector(".menu-only > button").click(); true`);
            await new Promise((resolve) => setTimeout(resolve, 50));
            await evaluate(`document.querySelector(".panel-only > button").click(); true`);
            await new Promise((resolve) => setTimeout(resolve, 50));
            const panelOpenedByClick = await evaluate(`document.querySelector(".panel-only > button").getAttribute("aria-expanded") === "true"`);
            await evaluate(`document.querySelector(".topbar > .help-block .help-toggle").click(); true`);
            await new Promise((resolve) => setTimeout(resolve, 50));
            const labelHelp = await evaluate(`(() => {
              const block = document.querySelector(".topbar > .help-block");
              const more = block.querySelector(".help-more");
              const rect = more.getBoundingClientRect();
              return { expanded: block.querySelector(".help-toggle").getAttribute("aria-expanded"),
                hint: block.querySelector(".hint-text").textContent, title: document.querySelector(".badge.instance").title,
                moreVisible: rect.width > 0 && rect.height > 0 && more.textContent.includes(${JSON.stringify(longLabel)}) };
            })()`);
            interactions[key] = { menuBefore, menuOpened, menuOpenedByKey, panelOpened, panelOpenedByClick, panelState, panelText, labelHelp };
          }
        }
        console.log(JSON.stringify({ cases, tablet, interactions }));
      } finally {
        if (ws?.readyState === WebSocket.OPEN) {
          try { await send("Browser.close"); } catch { /* Edge may have already closed. */ }
        }
        ws?.close();
        await closeEdge(browser, port);
        httpServer.close();
      }
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_CLOSE_JS + script, str(STATIC_DIR), str(EDGE), str(tmp_path / "edge-topbar-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    cases = output["cases"]
    for name, m in cases.items():
        assert m["fits"], f"{name}: horizontal overflow"
        assert m["topbarFits"], f"{name}: topbar internal horizontal overflow"
        assert m["h1Rects"] == 1, f"{name}: Multi-Agent wrapped into {m['h1Rects']} lines"
        assert m["h1Unclipped"], f"{name}: Multi-Agent clipped"
        assert m["topbarHeight"] <= 56, f"{name}: topbar height {m['topbarHeight']} > 56"
        assert m["mockVisible"] == ("no_mock" not in name), f"{name}: MOCK badge visibility is wrong"
        assert m["maxChildHeight"] <= 56, f"{name}: child height {m['maxChildHeight']} > 56"
        assert m["minHitH"] >= 44, f"{name}: target height < 44 ({m['minHitH']})"
        if not name.startswith("1280_"):
            assert m["flexWrap"] == "nowrap", f"{name}: topbar allows wrapping"
            assert m["minHitW"] >= 44, f"{name}: target width < 44 ({m['minHitW']})"
            assert m["menuLabelHidden"], f"{name}: Menu label is visible"
            if "thread" in name:
                assert m["panelLabelHidden"], f"{name}: Context label is visible"
        else:
            side_width = int(name.split("_")[1])
            assert m["sideWidth"] == f"{side_width}px", f"{name}: sidebar width override was lost"
            assert abs(m["topbarWidth"] - side_width) <= 1, f"{name}: measured a different sidebar width"
            assert m["sideHideRight"] <= m["topbarRight"] + 1, f"{name}: sidebar hide button overflows"
        assert not m["overlappingTargets"], f"{name}: touch targets overlap: {m['overlappingTargets']}"
        if "help_open" in name:
            assert m["labelHelpVisible"], f"{name}: full label is not visible in the open help"
            assert m["labelHintShown"], f"{name}: the label's explanation is missing from its open help"
        if "no_label" not in name and "short" not in name:
            assert m["badgeTitle"] == "Forty character instance label for QA 01", f"{name}: full label title missing"
        if not name.startswith("1280_"):
            assert m["menuText"] == ("Menú" if "_es_" in name else "Menu"), f"{name}: Menu accessible name changed"
            assert m["menuHint"], f"{name}: Menu help description missing"
            if "thread" in name:
                assert m["dotVisible"], f"{name}: Context content dot is missing"
                assert m["panelText"].startswith("Contexto" if "_es_" in name else "Context"), f"{name}: Context accessible name changed"
                assert m["panelHint"], f"{name}: Context help description missing"
    tablet = output["tablet"]
    assert sum("_targets_" in name for name in tablet) == 8  # 2 languages x help on/off x MOCK on/off
    for name, m in tablet.items():   # 600 to 899 px: the bar's other helps keep their own line
        assert m["fits"], f"{name}: horizontal overflow"
        assert not m["overlappingTargets"], f"{name}: touch targets overlap: {m['overlappingTargets']}"
        if "context_help_open" in name:
            assert m["panelHintShown"], f"{name}: the Context help lost its explanation line"
            continue
        assert m["badgeTitle"] == "Forty character instance label for QA 01", f"{name}: full label title missing"
        if "label_help_open" in name:
            assert m["labelHelpVisible"] and m["labelHintShown"], f"{name}: the open label help misses the name or its explanation"
        else:
            assert m["topbarFits"], f"{name}: topbar internal horizontal overflow"
            assert m["topbarHeight"] <= 56, f"{name}: topbar height {m['topbarHeight']} > 56"
            assert m["mockVisible"] == ("no_mock" not in name), f"{name}: MOCK badge visibility is wrong"
            assert m["minHitW"] >= 44 and m["minHitH"] >= 44, f"{name}: target smaller than 44 px ({m['minHitW']} x {m['minHitH']})"
    for width in (390, 375):
        for lang in ("es", "en"):
            assert cases[f"{width}_{lang}_home_help"]["visibleButtons"] == 3  # Menu + 2 compact '?' toggles
            assert cases[f"{width}_{lang}_thread_help_no_label"]["visibleButtons"] == 4  # Menu + Context + 2 '?' toggles
            assert cases[f"{width}_{lang}_thread_help_label"]["visibleButtons"] == 5  # Menu + Context + 3 '?' toggles
            assert 32 <= cases[f"{width}_{lang}_thread_help_label"]["badgeWidth"] <= 120
            assert cases[f"{width}_{lang}_home_help"]["badgeWidth"] >= cases[f"{width}_{lang}_thread_help_label"]["badgeWidth"]
            assert cases[f"{width}_{lang}_thread_no_help_label"]["badgeWidth"] >= cases[f"{width}_{lang}_thread_help_label"]["badgeWidth"]
    for name, interaction in output["interactions"].items():
        assert interaction["menuBefore"]["label"] == ("Menú" if name.startswith("es_") else "Menu")
        assert interaction["menuBefore"]["described"]
        assert interaction["menuOpened"], f"{name}: Menu click did not open the drawer"
        assert interaction["menuOpenedByKey"], f"{name}: Menu Enter did not open the drawer"
        assert interaction["panelOpened"], f"{name}: Context Enter did not open the panel: {interaction['panelState']}"
        assert interaction["panelOpenedByClick"], f"{name}: Context click did not open the panel"
        assert interaction["panelText"].startswith("Contexto" if name.startswith("es_") else "Context")
        assert interaction["labelHelp"] == {"expanded": "true", "hint": "The name set for this instance. It also appears in the tab title." if name.startswith("en_") else "Es el nombre que se puso a esta instancia. También aparece en el título de la pestaña.",
                                             "title": "Forty character instance label for QA 01", "moreVisible": True}


@needs_node
@needs_edge
def test_empty_new_session_with_recent_folders_and_the_global_list_fits_at_desktop_and_phone_widths(tmp_path):
    """GUI5-T27: the real «New session» start screen inside the real Shell, simple mode, with four recent folders (a long one,
    a synced one and an unreachable one) above the global list of recent conversations, at 1280, 390 and 375 px."""
    script = r"""
      import { spawn } from "node:child_process";
      import { existsSync, readFileSync } from "node:fs";
      import { createServer as createHttpServer } from "node:http";
      import { createServer as createNetServer } from "node:net";
      import { extname, resolve } from "node:path";

      const staticDir = resolve(process.argv[1]);
      const edge = process.argv[2];
      const profile = process.argv[3];
      const MIME = { ".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".json": "application/json; charset=utf-8" };
      const freePort = () => new Promise((res) => {
        const s = createNetServer();
        s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); });
      });
      const page = `<!doctype html><html><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <link rel="stylesheet" href="/gui/static/app.css"><link rel="stylesheet" href="/gui/static/panels.css">
        <link rel="stylesheet" href="/gui/static/new-session.css">
        </head><body><div id="app"></div><script type="module">
          import { html, render } from "/gui/static/vendor/htm-preact-standalone.module.js";
          import { Shell } from "/gui/static/js/shell.js";
          import { NewSession } from "/gui/static/js/new-session.js";
          import { setLanguage } from "/gui/static/js/i18n.js";
          import { setCurrentMode } from "/gui/static/js/gui-mode.js";
          import { writeHelpMode } from "/gui/static/js/shell-state.js";
          const LONG = "quarterly-reports-and-shared-drafts-for-every-regional-office-2027";
          const folders = [
            { id: "fld-1", name: LONG, path: "D:\\\\Projects\\\\Clients\\\\Example\\\\" + LONG, permission: "write",
              office_id: "cafe", area_id: null, project_name: "Menu", mode: "orchestrator", available: true, warnings: [] },
            { id: "fld-2", name: "Shared notes", path: "D:\\\\Sync\\\\OneDrive\\\\Shared notes", permission: "read", office_id: null,
              area_id: null, project_name: null, mode: "single", available: true, warnings: [{ code: "cloud_synced", message: "x" }] },
            { id: "fld-3", name: "old-drive", path: "E:\\\\old-drive", permission: "read", office_id: null, area_id: null,
              project_name: null, mode: "single-executor", available: false, unavailable_reason: "drive_or_folder_missing", warnings: [] },
            { id: "fld-4", name: "site-web", path: "D:\\\\Projects\\\\site-web", permission: "read", office_id: null, area_id: null,
              project_name: null, mode: null, available: true, warnings: [] },
          ];
          const runs = [
            { id: "run-1", title: "Weekly menu for the three shops and the catering orders", status: "completed", project_name: "Menu" },
            { id: "run-2", title: "Supplier list", status: "waiting_approval", project_name: "Menu" },
          ];
          const reply = (payload) => new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
          window.fetch = async (input) => {
            const path = String(input);
            if (path === "/gui/api/project-folders") return reply({ folders });
            if (path === "/gui/api/offices") return reply({ offices: [{ id: "cafe", name: "Example Café" }] });
            if (path.startsWith("/gui/api/runs")) return reply(runs);
            if (path === "/gui/api/connections") return reply({ connections: [] });
            if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
            if (path.startsWith("/gui/api/workflows") || path === "/gui/api/bundles") return reply([]);
            return reply({});
          };
          window.__mount = ({ lang, help }) => {
            setLanguage(lang);
            setCurrentMode("simple");
            writeHelpMode(help);
            render(html\`<\${Shell} status="connected" statusText="Connected" mock=\${false} hasSubject=\${false}
              sidebar=\${html\`<div>side</div>\`} panel=\${html\`<div>panel</div>\`}><\${NewSession} token="fake" mock=\${false} /><//>\`,
              document.getElementById("app"));
          };
          window.__ready = true;
        </script></body></html>`;
      const httpServer = createHttpServer((req, res) => {
        const urlPath = (req.url || "/").split("?")[0];
        if (urlPath === "/test-new.html") {
          res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
          res.end(page);
          return;
        }
        if (urlPath.startsWith("/gui/static/")) {
          const full = resolve(staticDir, urlPath.slice("/gui/static/".length));
          if (full.startsWith(staticDir) && existsSync(full)) {
            res.writeHead(200, { "Content-Type": MIME[extname(full)] || "application/octet-stream" });
            res.end(readFileSync(full));
            return;
          }
        }
        res.writeHead(404);
        res.end("not found");
      });
      const httpPort = await freePort();
      await new Promise((r) => httpServer.listen(httpPort, "127.0.0.1", r));
      const port = await freePort();
      const browser = spawn(edge, ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
        `--remote-debugging-port=${port}`, "--remote-debugging-address=127.0.0.1", `--user-data-dir=${profile}`, "about:blank"],
        { stdio: "ignore" });
      let ws;
      try {
        let version;
        for (let i = 0; i < 150 && !version; i++) {
          try { version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); }
          catch { await new Promise((r) => setTimeout(r, 100)); }
        }
        if (!version) throw new Error("Edge did not open its debugging port");
        const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json();
        ws = new WebSocket(target.webSocketDebuggerUrl);
        await new Promise((r, reject) => { ws.onopen = r; ws.onerror = reject; });
        let next = 0;
        const pending = new Map();
        ws.onmessage = ({ data }) => {
          const message = JSON.parse(data);
          if (pending.has(message.id)) { pending.get(message.id)(message); pending.delete(message.id); }
        };
        const send = (method, params = {}) => new Promise((r) => {
          const id = ++next;
          pending.set(id, r);
          ws.send(JSON.stringify({ id, method, params }));
        }).then((message) => {
          if (message.error) throw new Error(`${method}: ${message.error.message}`);
          return message.result;
        });
        const evaluate = async (expression) => (await send("Runtime.evaluate",
          { expression, returnByValue: true, awaitPromise: true })).result.value;
        await send("Page.enable");
        await send("Runtime.enable");
        const cases = {};
        for (const [width, height] of [[1280, 800], [390, 844], [375, 812]]) {
          for (const lang of ["en", "es"]) for (const help of [false, true]) {
            await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 600 });
            await send("Page.navigate", { url: `http://127.0.0.1:${httpPort}/test-new.html#new` });
            for (let i = 0; i < 600; i++) {
              if (await evaluate(`Boolean(window.__ready)`)) break;
              await new Promise((r) => setTimeout(r, 50));
            }
            await evaluate(`window.__mount(${JSON.stringify({ lang, help })}); true`);
            for (let i = 0; i < 600; i++) {
              if (await evaluate(`document.querySelectorAll(".ns-folder-card").length === 4 && document.querySelectorAll(".ns-recent-card").length > 0`)) break;
              await new Promise((r) => setTimeout(r, 50));
            }
            await evaluate(`document.querySelector(".ns-resume").open = true`);   // UX-T09: the lists are folded under the box
            await new Promise((r) => setTimeout(r, 100));
            cases[`${width}_${lang}_${help ? "help" : "no_help"}`] = await evaluate(`(() => {
              const shown = (el) => {
                for (let cur = el; cur; cur = cur.parentElement) {
                  const style = getComputedStyle(cur);
                  if (style.display === "none" || style.visibility === "hidden") return false;
                }
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
              };
              // A help button is a 24 px circle whose ::after inset grows its touch area (app.css), as in the rest of the app.
              const hit = (el) => { const r = el.getBoundingClientRect(); const grow = Math.max(0, -parseFloat(getComputedStyle(el, "::after").top) || 0);
                return { left: r.left - grow, right: r.right + grow, top: r.top - grow, bottom: r.bottom + grow }; };
              const overlaps = (a, b) => a.left < b.right - .5 && b.left < a.right - .5 && a.top < b.bottom - .5 && b.top < a.bottom - .5;
              const folders = document.querySelector(".ns-folders");
              const recent = document.querySelector(".ns-recent");
              const targets = [folders, recent].flatMap((section) => section ? [...section.querySelectorAll("a, button")] : []).filter(shown);
              const boxes = targets.map((el) => ({ cls: el.className, box: hit(el) }));
              const overlapping = [];
              for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
                if (overlaps(boxes[i].box, boxes[j].box)) overlapping.push([boxes[i].cls, boxes[j].cls]);
              }
              const cards = [...document.querySelectorAll(".ns-folder-card")].filter(shown);
              const sectionBox = folders.getBoundingClientRect();
              const longCard = cards.find((el) => el.title.includes("quarterly-reports"));
              const longPath = longCard.querySelector(".ns-folder-card-path");
              const longName = longCard.querySelector(".ns-folder-card-name");
              const gone = cards.find((el) => el.title === "E:\\\\old-drive");
              const composer = document.querySelector(".ns-composer");
              // The box is sticky at the foot of the screen (GUI4-T04), so the order is read in the page, and once scrolled to
              // the end the global list must sit above the box: nothing stays hidden under it.
              const follows = (a, b) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
              const foldersFirst = follows(folders, recent) && sectionBox.bottom <= recent.getBoundingClientRect().top + .5;
              // A target reached with the keyboard never stays under the sticky box (WCAG 2.4.11): from the top, focus each one
              // in order, as Tab does, and nothing of it may sit under the box.
              const scrollers = [...new Set([document.scrollingElement, ...document.querySelectorAll(".content, main")])].filter(Boolean);
              scrollers.forEach((el) => { el.scrollTop = 0; });
              const shell = document.querySelector(".ns-composer-shell");
              const hiddenOnFocus = [];
              for (const el of targets) {
                el.focus();
                const a = el.getBoundingClientRect();
                const b = shell.getBoundingClientRect();
                const hidden = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
                if (hidden > .5) hiddenOnFocus.push(el.className + " " + Math.round(hidden) + "/" + Math.round(a.height));
              }
              const shellHeight = Math.round(shell.getBoundingClientRect().height);
              document.activeElement?.blur();
              scrollers.forEach((el) => { el.scrollTop = el.scrollHeight; });
              // UX-T09: on a desktop the lists sit below the box (not sticky); on a phone the box stays at the foot and they sit above it.
              const sticky = getComputedStyle(shell).position === "sticky";
              const aboveBox = recent.getBoundingClientRect().bottom <= composer.getBoundingClientRect().top + .5;
              const belowBox = recent.getBoundingClientRect().top >= composer.getBoundingClientRect().bottom - .5;
              const uncovered = sticky ? aboveBox : belowBox;
              return {
                fits: document.documentElement.scrollWidth <= window.innerWidth,
                cards: cards.length,
                recentCards: [...document.querySelectorAll(".ns-recent-card")].filter(shown).length,
                viewAll: [...recent.querySelectorAll("a.btn")].filter(shown).map((el) => el.getAttribute("href")),
                minTarget: Math.min(...boxes.map(({ box }) => Math.min(box.right - box.left, box.bottom - box.top))),
                small: boxes.filter(({ box }) => Math.min(box.right - box.left, box.bottom - box.top) < 44).map(({ cls }) => cls),
                overlapping,
                cardsInside: cards.every((el) => { const r = el.getBoundingClientRect(); return r.left >= sectionBox.left - .5 && r.right <= sectionBox.right + .5; }),
                cardsUnclipped: cards.every((el) => el.scrollWidth <= el.clientWidth + 1),
                longTitle: longCard.title,
                pathEllipsis: getComputedStyle(longPath).textOverflow === "ellipsis" && longPath.scrollWidth > longPath.clientWidth,
                nameInside: longName.getBoundingClientRect().right <= longCard.getBoundingClientRect().right + .5,
                goneBadge: gone.querySelector(".ns-folder-card-badge")?.textContent || "",
                foldersAboveRecent: foldersFirst,
                recentAboveComposer: uncovered,
                helpCount: [...folders.querySelectorAll(".help-toggle")].filter(shown).length,
                hiddenOnFocus,
                shellHeight,
              };
            })()`);
          }
        }
        console.log(JSON.stringify(cases));
      } finally {
        if (ws?.readyState === WebSocket.OPEN) {
          try { await send("Browser.close"); } catch { /* Edge may have already closed. */ }
        }
        ws?.close();
        await closeEdge(browser, port);
        httpServer.close();
      }
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_CLOSE_JS + script, str(STATIC_DIR), str(EDGE), str(tmp_path / "edge-new-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert result.returncode == 0, result.stderr
    cases = json.loads(result.stdout)
    assert len(cases) == 12
    long_path = r"D:\Projects\Clients\Example\quarterly-reports-and-shared-drafts-for-every-regional-office-2027"
    for name, m in cases.items():
        assert m["fits"], f"{name}: horizontal overflow"
        assert m["cards"] == 4, f"{name}: {m['cards']} recent folders shown"
        assert m["recentCards"] >= 1 and m["viewAll"] == ["#sessions"], f"{name}: the global list is not reachable"
        assert m["minTarget"] >= 44, f"{name}: targets under 44 px: {m['small']}"
        assert not m["overlapping"], f"{name}: overlapping targets {m['overlapping']}"
        assert m["cardsInside"] and m["cardsUnclipped"], f"{name}: a folder card leaves its section"
        assert m["longTitle"] == long_path and m["pathEllipsis"] and m["nameInside"], f"{name}: the long path is not shortened"
        assert m["goneBadge"] == ("Unavailable" if "_en_" in name else "No disponible"), name
        assert m["foldersAboveRecent"] and m["recentAboveComposer"], f"{name}: sections out of order"
        assert m["helpCount"] == (1 if name.endswith("_help") and not name.endswith("no_help") else 0), name
        assert m["hiddenOnFocus"] == [], f"{name}: under the {m['shellHeight']} px box on focus: {m['hiddenOnFocus']}"
