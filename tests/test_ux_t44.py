# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T44: two-line chat titles in the sidebar and the folder page, and a quiet «Paused» dot for paused chats and jobs."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui2_components import rule, sheet
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_gui5_t48 import MODEL, UNTIL, run_node
from tests.test_gui_project_folders import run_folder_scene
from tests.test_gui9_new_session_visual import FOLDER_OFFICE_ROUTES
from tests.test_ux_t11 import FOLDERS, run_scene as sidebar_scene
from tests.test_ux_t12 import run_page

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

STAMP = "2026-12-10T10:00:00Z"
APPS = ("claude_cli", "codex_cli", "copilot_cli", "antigravity_cli", "custom_recipe")


# --- Criterion 2 & 3: paused dot vs working and waiting_human dots --------------------------------------------------------

@needs_node
def test_paused_dot_exists_in_labels_and_both_dictionaries():
    out = run_node(MODEL + f"""
      const labels = await import({json.dumps((JS / "ui" / "labels.js").as_uri())});
      const out = {{ raw: labels.DEFAULT_LABELS.dot.paused || null, dots: m.DOTS }};
      for (const lang of ["en", "es"]) {{
        setLanguage(lang);
        const entry = labels.labelEntry(labels.DEFAULT_LABELS.dot, "paused");
        out[lang] = {{
          entry,
          text: m.dotText("paused", lang === "en" ? "Paused" : "Pausada"),
        }};
      }}
      console.log(JSON.stringify(out));
    """)
    assert out["raw"] is not None
    assert out["raw"]["shape"] == "bars" and not out["raw"].get("pulse")
    assert out["raw"]["tone"] == "warning"
    assert out["dots"]["paused"] == "En pausa"
    for lang, expected, said in (("en", "Paused", "Paused"), ("es", "En pausa", "En pausa (pausada)")):   # the same word is not said twice
        entry = out[lang]["entry"]
        assert entry["text"] == expected
        assert entry["pulse"] is False and entry["shape"] == "bars"
        assert out[lang]["text"] == said
        assert "working" not in out[lang]["text"].lower() and "trabajando" not in out[lang]["text"].lower()
    for lang, expected in (("en", "Paused"), ("es", "En pausa")):
        source = (STATIC_DIR / "i18n" / lang / "common.js").read_text(encoding="utf-8")
        assert f'"common.status.dot.paused.label": "{expected}"' in source
        assert source.index('"common.status.dot.paused.label"') > source.index('"common.status.dot.working.label"')


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_run_dot_gives_every_paused_chat_and_job_a_quiet_paused_dot_across_apps(lang):
    out = run_node(MODEL + f"""
      const {{ StatusChip }} = await import({json.dumps((JS / "ui" / "status-chip.js").as_uri())});
      setLanguage({json.dumps(lang)});
      const apps = {json.dumps(list(APPS))};
      const launches = apps.flatMap((executor_id, idx) => [
        {{ task_id: "gui-executor-" + String(idx) + "a".repeat(31), title: "Paused " + executor_id,
          state: "paused", status: "paused", executor_id, created_at: {json.dumps(STAMP)}, updated_at: {json.dumps(STAMP)} }},
        {{ task_id: "gui-executor-" + String(idx) + "b".repeat(31), title: "Changes " + executor_id,
          state: "needs_changes", status: "needs_changes", executor_id, created_at: {json.dumps(STAMP)}, updated_at: {json.dumps(STAMP)} }},
      ]);
      const launchRows = m.launchItems(launches).map((item) => {{
        const chip = StatusChip({{ status: item.dot, labels: "dot", variant: "dot", detail: item.detail }});
        const dotEl = chip.props.children[0];
        return {{
          app: item.app,
          dot: item.dot,
          detail: item.detail,
          cls: chip.props.class,
          title: chip.props.title,
          dotCls: dotEl.props.class,
          shape: dotEl.props["data-shape"],
        }};
      }});
      const run = m.runItems([{{ id: "r-paused", status: "paused", job_state: "paused" }}])[0];
      const runChip = StatusChip({{ status: run.dot, labels: "dot", variant: "dot", detail: run.detail }});
      const runDotEl = runChip.props.children[0];
      console.log(JSON.stringify({{
        direct: m.runDot("paused"),
        launchRows,
        run: {{ dot: run.dot, detail: run.detail, title: runChip.props.title, cls: runChip.props.class,
          dotCls: runDotEl.props.class, shape: runDotEl.props["data-shape"] }},
      }}));
    """)
    assert out["direct"] == "paused"
    expected_word = "Paused" if lang == "en" else "En pausa"
    forbidden = "Working" if lang == "en" else "Trabajando"
    assert len(out["launchRows"]) == len(APPS) * 2
    for row in out["launchRows"]:
        assert row["dot"] == "paused"
        assert row["cls"] == "status-dot tone-warning"
        assert row["dotCls"] == "dot" and "pulse" not in row["dotCls"]
        assert row["shape"] == "bars"
        assert row["title"].startswith(expected_word) and forbidden not in row["title"]
    assert out["run"]["dot"] == "paused" and out["run"]["dotCls"] == "dot" and out["run"]["shape"] == "bars"
    assert out["run"]["title"].startswith(expected_word) and forbidden not in out["run"]["title"]


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_working_chats_and_waiting_office_jobs_keep_their_dots_and_words(lang):
    out = run_node(MODEL + f"""
      const {{ StatusChip }} = await import({json.dumps((JS / "ui" / "status-chip.js").as_uri())});
      setLanguage({json.dumps(lang)});
      const renderDot = (item) => {{
        const chip = item.dotLabels
          ? StatusChip({{ status: item.dot, labels: item.dotLabels, variant: "dot" }})
          : StatusChip({{ status: item.dot, labels: "dot", variant: "dot", detail: item.detail }});
        const dotEl = chip.props.children[0];
        return {{
          dot: item.dot,
          detail: item.detail,
          cls: chip.props.class,
          title: chip.props.title,
          dotCls: dotEl.props.class,
          shape: dotEl.props["data-shape"],
        }};
      }};
      const activeSession = m.sessionItems([{{ id: "claude:1", source: "claude", title: "Live", status: "active" }}])[0];
      const workingLaunch = m.launchItems([{{ task_id: "gui-executor-1", title: "Working chat", status: "running",
        state: "running", executor_id: "codex_cli", created_at: {json.dumps(STAMP)}, updated_at: {json.dumps(STAMP)} }}])[0];
      const waitingReview = m.runItems([{{ id: "r-review", status: "waiting_human", waiting_reason: "review",
        job_state: "review", display_name: "Office · Area" }}])[0];
      const waitingDecision = m.runItems([{{ id: "r-decision", status: "waiting_human", waiting_reason: "execute_step",
        job_state: "decision", display_name: "Office · Area" }}])[0];
      console.log(JSON.stringify({{
        activeSession: renderDot(activeSession),
        workingLaunch: renderDot(workingLaunch),
        waitingReview: renderDot(waitingReview),
        waitingDecision: renderDot(waitingDecision),
      }}));
    """)
    working_word = "Working" if lang == "en" else "Trabajando"
    review_word = "Waiting for your review" if lang == "en" else "Espera tu revisión"
    decision_word = "Waiting for your decision" if lang == "en" else "Espera tu decisión"
    for item in (out["activeSession"], out["workingLaunch"]):
        assert item["dot"] == "working" and item["cls"] == "status-dot tone-success"
        assert item["dotCls"] == "dot pulse" and item["shape"] == "disc"
        assert item["title"].startswith(working_word)
    assert out["waitingReview"]["cls"] == "status-dot tone-warning" and out["waitingReview"]["shape"] == "diamond"
    assert out["waitingReview"]["dotCls"] == "dot" and out["waitingReview"]["title"] == review_word
    assert out["waitingDecision"]["cls"] == "status-dot tone-warning" and out["waitingDecision"]["shape"] == "diamond"
    assert out["waitingDecision"]["dotCls"] == "dot" and out["waitingDecision"]["title"] == decision_word


# --- Risk: a paused review must NOT count as working or auto-expand subagent rows ----------------------------------------

@needs_node
def test_paused_review_does_not_count_as_working_and_folds_under_its_chat():
    parent = "gui-executor-" + "a" * 32
    review_paused = parent + "-review-1"
    review_running = parent + "-review-2"
    model_out = run_node(MODEL + f"""
      const paused = m.launchItems([{{ task_id: {json.dumps(review_paused)}, parent_task_id: {json.dumps(parent)},
        role: "review", executor_id: "copilot_cli", status: "paused", state: "paused", title: "Paused review" }}])[0];
      const running = m.launchItems([{{ task_id: {json.dumps(review_running)}, parent_task_id: {json.dumps(parent)},
        role: "review", executor_id: "codex_cli", status: "running", state: "running", title: "Running review" }}])[0];
      console.log(JSON.stringify({{
        pausedDot: paused.dot,
        onlyPaused: m.subagentSummary([paused]),
        pausedAndContinued: m.subagentSummary([paused, {{ role: "continued", dot: "working" }}]),
        withRunning: m.subagentSummary([paused, running]),
      }}));
    """)
    assert model_out["pausedDot"] == "paused"
    assert model_out["onlyPaused"] == {"text": "1 review", "working": False}
    assert model_out["pausedAndContinued"] == {"text": "1 review", "working": False}
    assert model_out["withRunning"] == {"text": "2 reviews", "working": True}

    def sidebar_review(review_status: str) -> dict:
        data = {
            "sessions": [], "runs": [], "boards": [],
            "launches": [
                {"task_id": parent, "title": "Parent chat", "state": "submitted", "status": "submitted",
                 "folder_id": "f-alpha", "executor_id": "codex_cli", "created_at": STAMP, "updated_at": STAMP},
                {"task_id": review_paused, "parent_task_id": parent, "role": "review", "title": "Review it",
                 "state": review_status, "status": review_status, "folder_id": "f-alpha", "executor_id": "copilot_cli",
                 "created_at": STAMP, "updated_at": STAMP},
            ],
        }
        return sidebar_scene("""
          await settle();
          const group = byClass("side-group")[0];
          const toggle = one("side-sub-toggle", group);
          const list = one("side-children", group);
          const child = one("side-child-link", group);
          const dot = one("status-dot", child);
          const mark = dot ? dot.childNodes[0] : null;
          console.log(JSON.stringify({
            expanded: toggle ? toggle.getAttribute("aria-expanded") : null,
            hidden: list ? Boolean(list.hidden) : null,
            dotStatus: dot ? dot.getAttribute("data-status") : null,
            dotTitle: dot ? dot.getAttribute("title") : null,
            markClass: mark ? mark.getAttribute("class") : null,
            markShape: mark ? mark.getAttribute("data-shape") : null,
          }));
        """, data=data)

    paused_dom = sidebar_review("paused")
    assert paused_dom["expanded"] == "false" and paused_dom["hidden"] is True
    assert paused_dom["dotStatus"] == "paused" and paused_dom["dotTitle"] == "Paused"
    assert paused_dom["markClass"] == "dot" and paused_dom["markShape"] == "bars"

    running_dom = sidebar_review("running")
    assert running_dom["expanded"] == "true" and running_dom["hidden"] is False
    assert running_dom["dotStatus"] == "working" and running_dom["markClass"] == "dot pulse"


# --- Criterion 1: CSS rules for 2-line chat titles -----------------------------------------------------------------------

def test_chat_titles_wrap_to_two_lines_in_app_css_and_new_session_css_while_folder_names_stay_single_line():
    app_css = sheet()
    side_title = rule(app_css, ".side-title")
    side_meta = rule(app_css, ".side-meta")
    side_text = rule(app_css, ".side-text")
    assert "flex-direction: column" in side_text and "min-width: 0" in side_text
    assert "-webkit-line-clamp: 2" in side_title and "-webkit-box-orient: vertical" in side_title
    assert "display: -webkit-box" in side_title and "overflow: hidden" in side_title
    assert "overflow-wrap: anywhere" in side_title and "white-space: nowrap" not in side_title
    assert "white-space: nowrap" in side_meta and "text-overflow: ellipsis" in side_meta

    ns_css = re.sub(r"/\*.*?\*/", "", (STATIC_DIR / "new-session.css").read_text(encoding="utf-8"), flags=re.S)
    folder_card_name = rule(ns_css, ".ns-folder-card-name")
    folder_session_title = rule(ns_css, ".ns-folder-session-title")
    assert "white-space: nowrap" in folder_card_name and "text-overflow: ellipsis" in folder_card_name
    assert "-webkit-line-clamp: 2" in folder_session_title and "-webkit-box-orient: vertical" in folder_session_title
    assert "display: -webkit-box" in folder_session_title and "overflow: hidden" in folder_session_title
    assert "overflow-wrap: anywhere" in folder_session_title and "white-space: nowrap" not in folder_session_title


# --- Criterion 1, 2, 3 & 4: Edge geometry at 390 px and 1280 px, light and dark -----------------------------------------

MEASURE_UX_T44 = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const linePx = (el) => {
    const cs = getComputedStyle(el);
    const lh = parseFloat(cs.lineHeight);
    return Number.isFinite(lh) ? lh : parseFloat(cs.fontSize) * 1.5;
  };
  const sideItems = [...document.querySelectorAll(".sidebar .side-item:has(.side-meta)")];
  const folderPageItems = [...document.querySelectorAll(".project-page .project-page-chat")];
  const checkSideLike = (row) => {
    const outer = box(row);
    const title = row.querySelector(".side-title");
    const meta = row.querySelector(".side-meta");
    const tb = box(title), mb = box(meta);
    const lh = linePx(title);
    return {
      text: title.textContent,
      height: outer.height,
      inside: tb.left >= outer.left - 0.5 && tb.right <= outer.right + 0.5
        && mb.left >= outer.left - 0.5 && mb.right <= outer.right + 0.5
        && mb.bottom <= outer.bottom + 0.5,
      metaBelow: mb.top >= tb.bottom - 0.5,
      linesApprox: tb.height / lh,
      clamped: title.scrollHeight > title.clientHeight + 1,
      titleOverflowX: title.scrollWidth - title.clientWidth,
      rowOverflowX: row.scrollWidth - row.clientWidth,
    };
  };
  const folderSessions = [...document.querySelectorAll(".ns-folder-session")].map((row) => {
    const outer = box(row);
    const title = row.querySelector(".ns-folder-session-title");
    const meta = row.querySelector(".ns-folder-session-meta");
    const tb = box(title), mb = box(meta);
    const lh = linePx(title);
    return {
      text: title.textContent,
      height: outer.height,
      inside: tb.left >= outer.left - 0.5 && tb.right <= outer.right + 0.5
        && mb.left >= outer.left - 0.5 && mb.right <= outer.right + 0.5
        && mb.bottom <= outer.bottom + 0.5,
      metaBelow: mb.top >= tb.bottom - 0.5,
      linesApprox: tb.height / lh,
      clamped: title.scrollHeight > title.clientHeight + 1,
      titleOverflowX: title.scrollWidth - title.clientWidth,
      rowOverflowX: row.scrollWidth - row.clientWidth,
    };
  });
  const cardNames = [...document.querySelectorAll(".ns-folder-card-name")].map((node) => ({
    linesApprox: box(node).height / linePx(node),
    whiteSpace: getComputedStyle(node).whiteSpace,
  }));
  const pausedDots = [...document.querySelectorAll('.status-dot[data-status="paused"]')].map((el) => {
    const dot = el.querySelector(".dot");
    return {
      shape: dot?.getAttribute("data-shape"),
      pulse: dot?.classList.contains("pulse"),
      animation: dot ? getComputedStyle(dot).animationName : null,
      title: el.getAttribute("title"),
    };
  });
  const workingDots = [...document.querySelectorAll('.status-dot[data-status="working"]')].map((el) => {
    const dot = el.querySelector(".dot");
    return {
      shape: dot?.getAttribute("data-shape"),
      pulse: dot?.classList.contains("pulse"),
    };
  });
  return {
    dark: matchMedia("(prefers-color-scheme: dark)").matches,
    pageOverflow: document.documentElement.scrollWidth - innerWidth,
    sideRows: sideItems.map(checkSideLike),
    folderPageRows: folderPageItems.map(checkSideLike),
    folderSessions,
    cardNames,
    pausedDots,
    workingDots,
  };
})()"""


@needs_node
@needs_edge
def test_two_line_titles_and_quiet_paused_dots_fit_at_390_and_1280_in_light_and_dark_in_edge(tmp_path):
    short_title = "Quick check"
    side_two_line = "Review the quarterly budget summary totals"
    ns_two_line = "Review the quarterly budget summary and verify all totals"
    page_two_line = "Review the quarterly budget breakdown and verify all regional totals before publishing the final report"
    long_title = "Compare the draft against " + "verylongunspacedsegment" * 8
    side_launches = [
        {"task_id": "gui-executor-" + "1" * 32, "title": short_title, "state": "running", "status": "running",
         "folder_id": "f-alpha", "executor_id": "codex_cli", "created_at": "2026-12-10T10:03:00Z", "updated_at": "2026-12-10T10:03:00Z"},
        {"task_id": "gui-executor-" + "2" * 32, "title": side_two_line, "state": "paused", "status": "paused",
         "folder_id": "f-alpha", "executor_id": "claude_cli", "created_at": "2026-12-10T10:02:00Z", "updated_at": "2026-12-10T10:02:00Z"},
        {"task_id": "gui-executor-" + "3" * 32, "title": long_title, "state": "paused", "status": "paused",
         "folder_id": "f-alpha", "executor_id": "copilot_cli", "created_at": "2026-12-10T10:01:00Z", "updated_at": "2026-12-10T10:01:00Z"},
    ]
    page_launches = [
        side_launches[0],
        {**side_launches[1], "title": page_two_line},
        side_launches[2],
    ]
    runs = [
        {"id": "run-review", "workflow_id": "draft", "bundle": "bakery__menu", "display_name": "Bakery · Menu",
         "project_name": "Bakery", "status": "waiting_human", "waiting_reason": "review", "job_state": "review",
         "created_at": "2026-12-10T10:00:00Z", "updated_at": "2026-12-10T10:00:00Z"},
    ]
    side_out = sidebar_scene(SERIALIZE + """
      await settle();
      console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
    """, data={"sessions": [], "launches": side_launches, "runs": runs, "boards": []})
    page_out = run_page(SERIALIZE + f"""
      const fetched = globalThis.fetch;
      globalThis.fetch = async (path, options = {{}}) => {{
        const url = String(path);
        if (url.startsWith("/gui/api/executors/launches")) return {{ ok: true, status: 200, json: async () => ({{ launches: {json.dumps(page_launches)} }}) }};
        if (url.startsWith("/gui/api/sessions")) return {{ ok: true, status: 200, json: async () => ({{ sessions: [], hint: null }}) }};
        if (url.startsWith("/gui/api/runs")) return {{ ok: true, status: 200, json: async () => [] }};
        return fetched(path, options);
      }};
      await mount("f-alpha", {{ lang: "en" }});
      console.log(JSON.stringify({{ html: root.childNodes.map(toHtml).join("") }}));
    """, sessions=[])
    ns_sessions = [
        {"id": "claude:s1", "source": "claude", "surface": "cli", "native_id": "s1", "title": short_title,
         "status": "idle", "updated_at": "2026-12-07T10:03:00Z", "parent_id": None},
        {"id": "codex:s2", "source": "codex", "surface": "cli", "native_id": "s2", "title": ns_two_line,
         "status": "active", "updated_at": "2026-12-07T10:02:00Z", "parent_id": None},
        {"id": "copilot:s3", "source": "copilot", "surface": "cli", "native_id": "s3", "title": long_title,
         "status": "idle", "updated_at": "2026-12-07T10:01:00Z", "parent_id": None},
    ]
    ns_cards_out = run_folder_scene(FOLDER_OFFICE_ROUTES + SERIALIZE + """
      const root = await mount("en");
      await waitUntil(() => cards(root).length === 4, 5000, "four recent folders");
      console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
      render(null, root);
    """)
    ns_sessions_out = run_folder_scene(FOLDER_OFFICE_ROUTES + SERIALIZE + f"""
      api.folders[0].office_id = undefined;
      api.folders[0].area_id = undefined;
      api.sessions["fld-1"] = {json.dumps(ns_sessions)};
      const root = await mount("en");
      await waitUntil(() => cards(root).length === 4, 5000, "four recent folders");
      click(card(root, "site-web"));
      await waitUntil(() => allByClass(root, "ns-folder-session").length === 3, 5000, "three folder sessions");
      console.log(JSON.stringify({{ html: root.childNodes.map(toHtml).join("") }}));
      render(null, root);
    """)
    markup_wide = (
        f'<div class="app">{side_out["html"]}'
        f'<main class="content">{page_out["html"]}{ns_cards_out["html"]}{ns_sessions_out["html"]}</main></div>'
    )
    markup_narrow = (
        f'<div class="app" data-drawer="open">{side_out["html"]}'
        f'<main class="content">{page_out["html"]}{ns_cards_out["html"]}{ns_sessions_out["html"]}</main></div>'
    )
    pages = tmp_path / "pages.json"
    pages.write_text(json.dumps({"wide": markup_wide, "narrow": markup_narrow}), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(pages))}, "utf8"));
      for (const [width, height, key] of [[390, 844, "narrow"], [1280, 800, "wide"]]) {{
        await resize(width, height);
        for (const scheme of ["light", "dark"]) {{
          await send("Emulation.setEmulatedMedia", {{ features: [{{ name: "prefers-color-scheme", value: scheme }}] }});
          await load(pages[key], ".ns-folder-session");
          cases.push({{ width, scheme, ...(await evaluate({json.dumps(MEASURE_UX_T44)})) }});
        }}
      }}
    """
    cases = _run_edge(body, tmp_path)
    assert len(cases) == 4
    two_line_for = {"sideRows": side_two_line, "folderPageRows": page_two_line, "folderSessions": ns_two_line}
    for case in cases:
        assert case["dark"] is (case["scheme"] == "dark")
        assert case["pageOverflow"] <= 0, case
        for group_name in ("sideRows", "folderPageRows", "folderSessions"):
            rows = {row["text"]: row for row in case[group_name]}
            assert len(rows) >= 3, (case["width"], case["scheme"], group_name, rows)
            for row in rows.values():
                assert row["height"] >= 44 and row["inside"] and row["metaBelow"], (group_name, row)
                assert row["titleOverflowX"] <= 1 and row["rowOverflowX"] <= 1, (group_name, row)
            assert rows[short_title]["linesApprox"] < 1.4, (group_name, rows[short_title])
            two_row = rows[two_line_for[group_name]]
            assert 1.5 < two_row["linesApprox"] < 2.4, (group_name, two_row)
            assert 1.5 < rows[long_title]["linesApprox"] < 2.4 and rows[long_title]["clamped"] is True, (group_name, rows[long_title])
        assert all(card["linesApprox"] < 1.4 and card["whiteSpace"] == "nowrap" for card in case["cardNames"]), case["cardNames"]
        assert len(case["pausedDots"]) >= 4
        assert all(dot["shape"] == "bars" and dot["pulse"] is False and dot["animation"] == "none"
                   and dot["title"] == "Paused" for dot in case["pausedDots"]), case["pausedDots"]
        assert any(dot["shape"] == "disc" and dot["pulse"] is True for dot in case["workingDots"]), case["workingDots"]
        assert any(dot["shape"] == "diamond" and dot["pulse"] is False for dot in case["workingDots"]), case["workingDots"]
