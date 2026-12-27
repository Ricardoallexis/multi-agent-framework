# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T53: «More tools» of Settings can be pinned to the sidebar, in both modes.

Every row of «More tools» has a toggle (aria-pressed) beside its link, not inside it. It uses the same writePinnedSections and the same
storage key as the «Sidebar» block of advanced mode, so a pin made in one place shows in the other. The pinned tools are drawn in a
«Pinned» section of the sidebar (also in simple mode), in the order of «More tools», once each, with no reload. «Reset» releases them.

The models and the screens (a fake DOM) run in Node, skipped without it; the geometry runs in Edge (MAF_EDGE=1). Names are invented."""
from __future__ import annotations

import json
import re

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.gui_text import ui_text
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_ux_t01a import NODE, run_node as run_scene_node, run_scene
from tests.test_ux_t02 import run_customize
from tests.test_ux_t11 import run_scene as run_history_scene

JS = STATIC_DIR / "js"
KEY = "multiagent.gui.pinned-sections"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
STATE = json.dumps((JS / "shell-state.js").as_uri())
MODEL = json.dumps((JS / "customize-model.js").as_uri())
I18N = json.dumps((JS / "i18n.js").as_uri())


def keys(path) -> dict[str, str]:
    return dict(re.findall(r'^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)"', path.read_text(encoding="utf-8"), re.M))


# --- the model ---------------------------------------------------------------------------------------------------------------

@needs_node
def test_the_model_lists_the_tools_once_in_order_and_leaves_out_the_ones_the_bar_already_draws():
    out = run_scene_node(f"""
      const m = await import({MODEL});
      const section = (id, mode) => ({{ id, label: id, icon: "dot", mode }});
      const sections = [section("packages", "simple"), section("tasks", "simple"), section("floor_plan", "advanced"),
        section("concurrency", "simple"), section("usage", "simple")];
      const isView = (id) => id !== "concurrency";
      const ids = (rows) => rows.map((row) => row.id);
      console.log(JSON.stringify({{
        tools: m.MORE_TOOLS,
        simple: ids(m.moreToolRows(sections, "simple", isView)), advanced: ids(m.moreToolRows(sections, "advanced", isView)),
        pinned: ids(m.pinnedToolRows(sections, ["floor_plan", "tasks", "usage", "tasks", 3], "advanced", [], isView)),
        pinnedSimple: ids(m.pinnedToolRows(sections, ["floor_plan", "tasks"], "simple", [], isView)),
        drawn: ids(m.pinnedToolRows(sections, ["floor_plan", "tasks"], "advanced", ["tasks"], isView)),
        noView: ids(m.pinnedToolRows(sections, ["concurrency"], "advanced", [], isView)),
        junk: [m.pinnedToolRows(undefined, null, "simple"), m.moreToolRows(null, "simple")],
        row: m.moreToolRows(sections, "simple", isView)[1],
      }}));
    """)
    assert out["tools"] == ["packages", "tasks", "floor_plan", "concurrency"]
    assert out["simple"] == ["packages", "tasks"] and out["advanced"] == ["packages", "tasks", "floor_plan"]
    assert out["pinned"] == ["tasks", "floor_plan"]            # the order of «More tools», each once; «usage» is not a tool
    assert out["pinnedSimple"] == ["tasks"]                    # the advanced one stays pinned but is not shown in simple mode
    assert out["drawn"] == ["floor_plan"]                      # a tool a row of the bar already draws is not drawn twice
    assert out["noView"] == [] and out["junk"] == [[], []]
    assert out["row"] == {"id": "tasks", "label": "tasks", "icon": "dot", "mode": "simple"}


# --- «Settings › More tools» ------------------------------------------------------------------------------------------------

ROWS = r"""
  const KEY = "multiagent.gui.pinned-sections";
  const later = () => pause(150);   // Preact runs the effects (the choice listener) a little after the first draw
  const toolRows = () => all(one("customize-tools")).filter((node) => node.localName === "li");
  const pins = () => toolRows().map((li) => {
    const link = one("customize-tool", li);
    const button = buttons(li).find((node) => node.hasAttribute("aria-pressed"));
    const hint = button ? all(li).find((node) => (node.id || node.getAttribute("id")) === button.getAttribute("aria-describedby")) : null;
    return {
      id: parseRoute(link.getAttribute("href")).section, href: link.getAttribute("href"),
      label: button && button.getAttribute("aria-label"), pressed: button && button.getAttribute("aria-pressed"), text: button && text(button),
      type: button && (button.type || button.getAttribute("type")), inLink: Boolean(button) && all(link).includes(button),
      beside: Boolean(button) && button.parentNode === link.parentNode, hint: hint ? text(hint) : null,
      helpBlock: Boolean(one("help-block", li)),
    };
  });
  const toolButton = (id) => buttons(toolRows().find((li) => parseRoute(one("customize-tool", li).getAttribute("href")).section === id))
    .find((node) => node.hasAttribute("aria-pressed"));
  const stored = () => JSON.parse(saved.get(KEY) || "null");
  const sidebarPins = () => Object.fromEntries(buttons().filter((node) => /^Pin /.test(node.getAttribute("aria-label") || ""))
    .filter((node) => !/ to the sidebar$/.test(node.getAttribute("aria-label"))).map((node) => [node.getAttribute("aria-label"), node.getAttribute("aria-pressed")]));
  await later();
"""


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_every_tool_has_a_pin_toggle_beside_its_link_in_both_modes_and_the_link_still_opens_it(mode):
    out = run_customize(ROWS + 'console.log(JSON.stringify(pins()));', mode=mode)
    assert [row["id"] for row in out] == ["packages", "tasks", "floor_plan", "concurrency"]
    for row in out:
        assert row["href"] == "#" + row["id"] and row["type"] == "button" and row["pressed"] == "false"
        assert row["beside"] is True and row["inLink"] is False          # a click on the row text still navigates
        assert row["text"] == "Pin" and row["helpBlock"] is True and row["hint"], row
    assert [row["label"] for row in out] == ["Pin Packages to the sidebar", "Pin Tasks to the sidebar",
                                              "Pin Floor plan to the sidebar", "Pin Work at once to the sidebar"]


@needs_node
def test_pinning_and_unpinning_a_tool_writes_the_shared_key_and_flips_the_toggle():
    out = run_customize(ROWS + r"""
      const first = pins().map((row) => row.pressed);
      click(toolButton("floor_plan")); await later();
      const pinned = { rows: pins(), stored: stored() };
      click(toolButton("tasks")); await later();
      const two = stored();
      click(toolButton("floor_plan")); await later();
      const released = { rows: pins(), stored: stored() };
      console.log(JSON.stringify({ first, pinned, two, released }));
    """)
    assert out["first"] == ["false"] * 4
    rows = {row["id"]: row for row in out["pinned"]["rows"]}
    assert out["pinned"]["stored"] == ["floor_plan"]
    assert rows["floor_plan"]["pressed"] == "true" and rows["floor_plan"]["label"] == "Unpin Floor plan" and rows["floor_plan"]["text"] == "Unpin"
    assert rows["tasks"]["pressed"] == "false"
    assert out["two"] == ["floor_plan", "tasks"]
    after = {row["id"]: row for row in out["released"]["rows"]}
    assert out["released"]["stored"] == ["tasks"] and after["floor_plan"]["pressed"] == "false" and after["tasks"]["pressed"] == "true"
    assert after["floor_plan"]["label"] == "Pin Floor plan to the sidebar"


@needs_node
def test_a_pin_made_here_shows_in_the_sidebar_block_and_the_other_way_round():
    out = run_customize(ROWS + r"""
      click(toolButton("tasks")); await later();
      const fromMore = sidebarPins();
      const block = buttons().find((node) => node.getAttribute("aria-label") === "Pin Floor plan");
      click(block); await later();
      console.log(JSON.stringify({ fromMore, stored: stored(), rows: pins().map((row) => [row.id, row.pressed]), now: sidebarPins() }));
    """, mode="advanced")
    assert out["fromMore"]["Pin Tasks"] == "true" and out["fromMore"]["Pin Floor plan"] == "false"
    assert out["stored"] == ["tasks", "floor_plan"]
    assert out["rows"] == [["packages", "false"], ["tasks", "true"], ["floor_plan", "true"], ["concurrency", "false"]]
    assert out["now"]["Pin Tasks"] == "true" and out["now"]["Pin Floor plan"] == "true"


@needs_node
def test_a_pin_saved_before_shows_pressed_and_reset_releases_the_tools_too():
    out = run_customize(ROWS + r"""
      const before = pins().map((row) => row.pressed);
      const reset = buttons().find((node) => /^(Reset|Restablecer)$/.test(text(node)));
      click(reset); await later();
      console.log(JSON.stringify({ before, after: pins().map((row) => row.pressed), stored: stored() }));
    """, saved={KEY: json.dumps(["concurrency", "tasks", "usage"])})
    assert out["before"] == ["false", "true", "false", "true"]
    assert out["after"] == ["false"] * 4 and out["stored"] == []


@needs_node
def test_with_blocked_storage_the_toggle_works_on_the_open_page_and_is_not_remembered():
    out = run_customize(ROWS + r"""
      click(toolButton("floor_plan")); await later();
      console.log(JSON.stringify({ pressed: pins().map((row) => row.pressed), kept: Object.keys(Object.fromEntries(saved)).length,
        warning: Boolean(one("message")) }));
    """, blocked=True)
    assert out["pressed"] == ["false", "false", "true", "false"] and out["kept"] == 0 and out["warning"] is True


@needs_node
def test_the_names_and_the_help_of_the_toggle_are_in_spanish_too():
    out = run_customize(ROWS + r"""
      click(toolButton("floor_plan")); await later();
      console.log(JSON.stringify(pins()));
    """, lang="es")
    labels = {row["id"]: row["label"] for row in out}
    assert labels["tasks"] == "Fijar Tareas en la barra lateral" or labels["tasks"].startswith("Fijar ")
    assert labels["floor_plan"].startswith("Quitar ") and labels["floor_plan"].endswith(" de la barra lateral")
    assert out[1]["text"] == "Fijar" and out[2]["text"] == "Quitar" and all(row["hint"] for row in out)


# --- the sidebar -------------------------------------------------------------------------------------------------------------

BAR = r"""
  const { writePinnedSections } = await import(__STATE__);
  const pinnedSection = () => byClass("side-section").find((node) => node.getAttribute("data-section") === "pinned") || null;
  const pinnedFacts = () => {
    const section = pinnedSection();
    return section ? { title: text(one("side-section-toggle", section)), rows: byClass("side-item", section).map((link) => ({
      tag: link.localName, href: link.getAttribute("href"), name: text(one("side-title", link)), icon: all(link).some((node) => node.localName === "svg") })) } : null;
  };
  const inDialog = (node) => { for (let up = node.parentNode; up; up = up.parentNode) if (up.localName === "dialog") return true; return false; };
  const times = (label) => controls(one("side")).filter((node) => text(node) === label && !inDialog(node)).length;
  const sectionIds = () => byClass("side-section").map((node) => node.getAttribute("data-section"));
  const frame = async () => { await pause(80); };
"""


def bar(steps: str, **kwargs) -> dict:
    return run_scene(BAR.replace("__STATE__", STATE) + steps, **kwargs)


@needs_node
def test_simple_mode_draws_the_pinned_tools_in_a_pinned_section_with_icon_and_name():
    out = bar(r"""
      draw("simple"); await ready();
      console.log(JSON.stringify({ pinned: pinnedFacts(), sections: sectionIds(), once: times("Floor plan") }));
    """, stored={KEY: json.dumps(["floor_plan"])})
    assert out["pinned"]["rows"] == [{"tag": "a", "href": "#floor_plan", "name": "Floor plan", "icon": True}]
    assert "Pinned" in out["pinned"]["title"] and out["sections"][0] == "pinned" and out["once"] == 1


@needs_node
def test_without_pins_the_section_is_not_drawn_and_a_pin_that_is_not_a_tool_does_not_draw_it():
    out = bar(r"""
      draw("simple"); await ready();
      const none = { pinned: pinnedFacts(), sections: sectionIds() };
      draw("advanced"); await ready();
      console.log(JSON.stringify({ none, advanced: pinnedFacts() }));
    """)
    assert out["none"]["pinned"] is None and "pinned" not in out["none"]["sections"] and out["advanced"] is None
    other = bar(r"""
      draw("simple"); await ready();
      console.log(JSON.stringify({ pinned: pinnedFacts() }));
    """, stored={KEY: json.dumps(["usage", "runs", "ghost"])})
    assert other["pinned"] is None


@needs_node
def test_a_pin_or_an_unpin_shows_at_once_without_reloading_and_follows_the_order_of_more_tools():
    out = bar(r"""
      draw("simple"); await ready();
      const start = pinnedFacts();
      writePinnedSections(["floor_plan"]); await frame();
      const one_ = pinnedFacts().rows.map((row) => row.name);
      writePinnedSections(["floor_plan", "concurrency", "tasks"]); await frame();
      const three = pinnedFacts().rows.map((row) => row.href);
      writePinnedSections(["concurrency"]); await frame();
      const left = pinnedFacts().rows.map((row) => row.name);
      writePinnedSections([]); await frame();
      console.log(JSON.stringify({ start, one_, three, left, end: pinnedFacts(), sections: sectionIds() }));
    """)
    assert out["start"] is None and out["one_"] == ["Floor plan"]
    assert out["three"] == ["#tasks", "#floor_plan", "#concurrency"]       # the order of «More tools», not the order of the pins
    assert out["left"] == ["Work at once"] and out["end"] is None and "pinned" not in out["sections"]


@needs_node
def test_a_pinned_tool_is_drawn_once_in_both_modes():
    out = bar(r"""
      const labels = ["Tasks", "Floor plan"];
      draw("simple"); await ready();
      const simple = { section: Boolean(pinnedSection()), times: labels.map(times) };
      draw("advanced"); await ready();
      const advanced = { section: Boolean(pinnedSection()), times: labels.map(times) };
      draw("simple"); await ready();
      console.log(JSON.stringify({ simple, advanced, back: { section: Boolean(pinnedSection()), times: labels.map(times) } }));
    """, stored={KEY: json.dumps(["floor_plan", "tasks"])})
    assert out["simple"] == {"section": True, "times": [1, 1]}
    assert out["advanced"] == {"section": False, "times": [1, 1]}       # advanced mode already draws a pin as a row of the bar
    assert out["back"] == out["simple"]


@needs_node
def test_the_pinned_section_speaks_spanish():
    out = bar(r"""
      draw("simple"); await ready();
      console.log(JSON.stringify({ pinned: pinnedFacts() }));
    """, stored={KEY: json.dumps(["tasks"])}, lang="es")
    assert "Fijadas" in out["pinned"]["title"] and out["pinned"]["rows"][0]["href"] == "#tasks"


# --- texts and sources ---------------------------------------------------------------------------------------------------------

NEW_CUSTOMIZE = ["customize.pin_tool_label", "customize.unpin_tool_label", "customize.unpin"]


def test_the_new_texts_exist_in_english_and_spanish_with_the_names_the_card_asks_for():
    en, es = keys(STATIC_DIR / "i18n" / "en" / "customize.js"), keys(STATIC_DIR / "i18n" / "es" / "customize.js")
    for key in NEW_CUSTOMIZE:
        assert key in en and key in es, key
    assert en["customize.pin_tool_label"] == "Pin {name} to the sidebar" and en["customize.unpin_tool_label"] == "Unpin {name}"
    assert es["customize.pin_tool_label"] == "Fijar {name} en la barra lateral"
    assert es["customize.unpin_tool_label"] == "Quitar {name} de la barra lateral"
    shell_en, shell_es = keys(STATIC_DIR / "i18n" / "en" / "shell.js"), keys(STATIC_DIR / "i18n" / "es" / "shell.js")
    assert shell_en["shell.pinned_heading"] == "Pinned" and shell_es["shell.pinned_heading"] == "Fijadas"
    for text in (en, es):
        assert "{name}" in text["customize.pin_tool_label"] and "{name}" in text["customize.unpin_tool_label"]


@needs_node
def test_the_help_of_the_toggle_exists_in_both_languages():
    out = run_scene_node(f"""
      const {{ setLanguage, t }} = await import({I18N});
      const {{ localizedHelp }} = await import({json.dumps((JS / "help-text.js").as_uri())});
      const read = (lang) => {{ setLanguage(lang); const help = localizedHelp("customize.pin_tool"); return help && {{ title: help.title, hint: help.hint, more: help.more.length }}; }};
      console.log(JSON.stringify({{ en: read("en"), es: read("es") }}));
    """)
    for lang in ("en", "es"):
        assert out[lang] and out[lang]["title"] and out[lang]["hint"] and out[lang]["more"] >= 1, out
    assert out["en"]["title"] != out["es"]["title"]


def test_the_sources_use_one_pin_store_no_inner_html_and_no_inline_style():
    customize, sidebar = ui_text(JS / "customize.js"), ui_text(JS / "sidebar.js")
    model = ui_text(JS / "customize-model.js")
    assert 'helpFor("customize.pin_tool"' in customize and 'topic="customize.pin_tool"' in customize
    assert customize.count("writePinnedSections(") >= 2 and "localStorage" not in customize      # the block and the tools: one writer
    assert "pinnedToolRows" in sidebar and "readPinnedSections" in sidebar and "pinned-sections" not in sidebar
    for source in (customize, sidebar, model):
        assert "innerHTML" not in source and "style=" not in source


# --- geometry in Edge (MAF_EDGE=1) -------------------------------------------------------------------------------------------

TOGGLES = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const toggles = [...document.querySelectorAll(".customize-tools button[aria-pressed]")];
  const links = [...document.querySelectorAll(".customize-tool")];
  return {
    scroll: document.documentElement.scrollWidth - innerWidth, toggles: toggles.length,
    min: Math.min(...toggles.map((el) => Math.min(box(el).width, box(el).height))),
    inside: toggles.concat(links).every((el) => box(el).left >= -0.5 && box(el).right <= innerWidth + 0.5),
    apart: toggles.every((el, i) => box(el).left >= box(links[i]).right - 0.5 || box(el).top >= box(links[i]).bottom - 0.5),
    linkMin: Math.min(...links.map((el) => box(el).height)),
  };
})()"""


@needs_node
@needs_edge
def test_the_toggles_are_44_px_and_fit_a_phone_and_a_desktop_in_edge(tmp_path):
    markup = run_customize(SERIALIZE + r"""
      click(buttons(one("customize-tools"))[0]); await pause(150);
      console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
    """)["html"]
    page = tmp_path / "customize.json"
    page.write_text(json.dumps({"html": markup}), encoding="utf-8")
    body = f"""
      const markup = JSON.parse(readFileSync({json.dumps(str(page))}, "utf8")).html;
      for (const [width, height] of [[390, 844], [1280, 800]]) {{
        await resize(width, height);
        await load(`<main class="content">${{markup}}</main>`, ".customize");
        await evaluate(`document.querySelectorAll("details").forEach((node) => {{ node.open = true; }})`);   // UX-T24: the block starts folded
        cases.push({{ width, ...(await evaluate({json.dumps(TOGGLES)})) }});
      }}
    """
    for case in _run_edge(body, tmp_path):
        assert case["scroll"] <= 0 and case["inside"] and case["toggles"] == 4 and case["apart"], case
        assert case["min"] >= 44 and case["linkMin"] >= 44, case


PINNED_MEASURE = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const rows = [...document.querySelectorAll('.side-section[data-section="pinned"] .side-item')];
  return { rows: rows.length, min: Math.min(...rows.map((el) => box(el).height)),
    inside: rows.every((el) => box(el).left >= -0.5 && box(el).right <= innerWidth + 0.5),
    scroll: document.documentElement.scrollWidth - innerWidth };
})()"""


@needs_node
@needs_edge
def test_the_pinned_rows_are_44_px_and_do_not_overflow_at_390_in_edge(tmp_path):
    out = run_history_scene(SERIALIZE + r"""
      store.set("multiagent.gui.pinned-sections", JSON.stringify(["tasks", "floor_plan", "concurrency"]));
      await settle();
      click(one("menu-only").childNodes[0]);
      await pause(200);
      console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
    """, data={"sessions": [], "launches": [], "runs": [], "boards": []}, narrow=True)
    page = tmp_path / "side.json"
    page.write_text(json.dumps({"page": out["html"]}), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(page))}, "utf8"));
      await resize(390, 844);
      await load(pages.page, ".side-scroll");
      cases.push(await evaluate({json.dumps(PINNED_MEASURE)}));
    """
    (case,) = _run_edge(body, tmp_path)
    assert case["rows"] == 3 and case["min"] >= 44 and case["inside"] and case["scroll"] <= 0, case
