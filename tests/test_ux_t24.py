# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T24: «Settings» starts with the mode and has three blocks that fold, and the sidebar's usage chip is seen whole.

Every setting that was there is still there, in its mode, with the same stored key and the same effect. The first block starts
open; what the person opens or folds stays that way while the screen is open, and a setting that could not be read or saved
opens its block. The warning of a review asks one plain question and the exact thresholds are folded right below it.

The screen runs in Node over a fake DOM (skipped without it); the real folds, the keyboard and the geometry run in Edge
(MAF_EDGE=1) with the fake server of UX-T18 and invented data."""
from __future__ import annotations

import json
import re

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_ux_t01a import NOW, _draw, run_scene
from tests.test_ux_t02 import ALL_VIEWS, CUSTOMIZE, _browser, needs_node, run_node
from tests.test_ux_t18 import run_app

JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"
BLOCKS = {"en": ["Language and appearance", "Notifications and usage", "Arrange the screen"],
          "es": ["Idioma y aspecto", "Avisos y uso", "Organizar la pantalla"]}
MODE_TITLE = {"en": "Simple / advanced mode", "es": "Modo simple / avanzado"}
QUESTION = {"en": "When another app reviews your work and has little usage left, should it ask you first?",
            "es": "Cuando otra app revisa tu trabajo y le queda poco uso, ¿aviso antes?"}
WARNING, SCOPE = "/gui/api/settings/chain-quota-warning", "/gui/api/settings/chain-quota-accept-scope"

SERVER = r"""
  FakeNode.prototype.ontoggle = null;   // a browser's <details> has it, and Preact reads it to name the event «toggle»
  const calls = [];
  const server = { [WARNING]: "ask", [SCOPE]: "one_step" };
  const broken = new Set(__BROKEN__);
  const answer = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
  globalThis.fetch = async (path, options = {}) => {
    const method = options.method || "GET";
    const body = options.body ? JSON.parse(options.body) : null;
    if (method !== "GET") calls.push([method, path, body]);
    if (broken.has(method + " " + path)) return answer({ detail: { code: "internal", message: "Broken" } }, 500);
    if (path === "/gui/api/settings/mode") return answer({ mode: body.mode });
    if (!(path in server)) throw new Error("Unexpected fake API request: " + method + " " + path);
    if (method === "PUT") server[path] = body.mode;
    return answer({ mode: server[path] });
  };
""".replace("WARNING", json.dumps(WARNING)).replace("SCOPE", json.dumps(SCOPE))

LOOK = r"""
  const groups = () => byClass("customize-group");
  const isOpen = (node) => node.hasAttribute("open");
  const open = () => groups().map(isOpen);
  // What a browser does when a person presses the title of a block: the fold moves and then it tells.
  const fold = async (at, value) => { const node = groups()[at];
    node.open = value; if (value) node.setAttribute("open", ""); else node.removeAttribute("open");
    node.emit("toggle", { target: node }); delete node.open; await pause(); };   // the fake DOM keeps the fold in the attribute
  const blockOf = (node) => { for (let up = node.parentNode; up; up = up.parentNode) if (hasClass(up, "customize-group")) return groups().indexOf(up); return -1; };
  const input = (name, value) => all().find((node) => node.localName === "input" && node.getAttribute("name") === name && node.value === value);
  const change = async (node, checked = true) => { node.checked = checked; node.emit("change", { target: node, currentTarget: node }); await pause(); };
  const named = (label) => buttons().find((node) => (node.getAttribute("aria-label") || text(node)) === label);
  const alerts = () => all().filter((node) => ["alert", "status"].includes(node.getAttribute?.("role"))).map((node) => [text(node), blockOf(node)]);
  const out = {};
"""


def scene(steps: str, *, mode: str = "simple", lang: str = "en", broken=(), saved=None) -> dict:
    body = (SERVER.replace("__BROKEN__", json.dumps(list(broken)))
            + CUSTOMIZE.replace("__VIEWS__", json.dumps(ALL_VIEWS)).replace("__START_MODE__", json.dumps(mode))
            + LOOK + steps + "\n  console.log(JSON.stringify(out));\n  render(null, root);\n")
    return run_node(_browser(body, mode=mode, lang=lang, permission="default", saved=saved, blocked=False))


# --- the order of the screen -----------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_the_mode_is_first_with_a_line_that_says_what_it_changes_and_three_blocks_follow(mode, lang):
    out = scene(r"""
      const first = all().find((node) => node.localName === "section");
      out.first = first.getAttribute("aria-label");
      out.checkbox = all(first).filter((node) => node.localName === "input").map((node) => [node.getAttribute("type") || node.type, node.checked]);
      out.info = text(one("customize-mode-info", first));
      out.titles = byClass("customize-group-title").map(text);
      out.infos = byClass("customize-group-info").map(text);
      out.tags = groups().map((node) => [node.localName, node.childNodes.filter((child) => child.nodeType === 1)[0].localName]);
      out.open = open();
      out.before = all().indexOf(first) < all().indexOf(groups()[0]);
    """, mode=mode, lang=lang)
    assert out["first"] == MODE_TITLE[lang] and out["before"] is True
    assert out["checkbox"] == [["checkbox", mode == "advanced"]]
    assert {"en": "advanced", "es": "avanzado"}[lang] in out["info"] and out["info"].count(".") == 1        # one sentence
    assert out["titles"] == BLOCKS[lang] and out["tags"] == [["details", "summary"]] * 3
    assert all(out["infos"]) and len(set(out["infos"])) == 3
    assert out["open"] == [True, False, False]


# Every setting of the screen before this card, with the block where it is now (-1: outside of them).
SETTINGS = {
    "mode": -1, "reset": -1, "language": 0, "accent": 0, "help": 0, "guide": 0,
    "notifications": 1, "chain-quota-warning": 1, "chain-quota-accept-scope": 1, "tools": 2, "pin-tool": 2,
}
ADVANCED = {"pins": 2, "card-changes": 2, "card-subagents": 2, "card-tokens": 2, "card-sources": 2}

WHERE = r"""
  const where = () => {
    const found = {};
    const put = (name, node) => { if (node) found[name] = blockOf(node); };
    put("mode", all().find((node) => node.localName === "input" && node.getAttribute("type") === "checkbox" || node.type === "checkbox"));
    put("reset", named("Reset")); put("help", all().find((node) => node.getAttribute?.("role") === "switch"));
    put("guide", buttons().find((node) => node.getAttribute("aria-haspopup") === "dialog")); put("notifications", switchButton());
    put("tools", one("customize-tool")); put("pin-tool", named("Pin Packages to the sidebar")); put("pins", named("Pin Usage"));
    for (const node of all()) if (node.localName === "input" && node.getAttribute("name")) put(node.getAttribute("name"), node);
    return found;
  };
"""


@needs_node
def test_every_setting_is_still_there_in_its_mode_and_each_one_is_in_its_block():
    out = scene(WHERE + "out.simple = where(); draw('advanced'); await pause(); out.advanced = where(); out.open = open();")
    assert out["simple"] == SETTINGS                                       # criterion 1
    assert out["advanced"] == {**SETTINGS, **ADVANCED}


@needs_node
def test_every_setting_keeps_its_key_its_value_and_its_effect():
    out = scene(r"""
      const kept = () => Object.fromEntries(saved);
      await change(input("language", "es")); out.language = kept(); out.page = document.documentElement.lang;
      await change(input("language", "en"));
      await change(input("accent", "verde"));
      click(all().find((node) => node.getAttribute?.("role") === "switch")); await pause();
      click(named("Pin Packages to the sidebar")); await pause();
      click(named("Pin Usage")); await pause();
      await change(input("card-tokens", "never"));
      await change(input("chain-quota-warning", "accept_on_confirm"));
      await change(input("chain-quota-accept-scope", "whole_chain"));
      await change(all().find((node) => node.localName === "input" && node.type === "checkbox"), false);
      out.stored = kept(); out.calls = calls.map((call) => [...call]);
      click(named("Reset")); await pause(); out.reset = kept();
      out.open = open();
    """, mode="advanced")
    stored = {key.removeprefix("multiagent.gui."): value for key, value in out["stored"].items()}
    assert "es" in [value for key, value in out["language"].items() if "lang" in key]
    assert stored["accent"] == "verde" and stored["help-mode"] == "on"
    assert json.loads(stored["pinned-sections"]) == ["packages", "usage"]
    assert json.loads(stored["context-cards"]) == {"tokens": "never"}
    assert out["calls"] == [["PUT", WARNING, {"mode": "accept_on_confirm"}], ["PUT", SCOPE, {"mode": "whole_chain"}],
                            ["POST", "/gui/api/settings/mode", {"mode": "simple"}]]
    reset = {key.removeprefix("multiagent.gui."): value for key, value in out["reset"].items()}
    assert reset["accent"] == "neutral" and json.loads(reset["pinned-sections"]) == []
    assert out["open"] == [True, False, False]                             # a choice does not move the folds


# --- the folds -------------------------------------------------------------------------------------------------------------

@needs_node
def test_a_block_stays_as_the_person_left_it_while_the_screen_is_open():
    out = scene(r"""
      await fold(2, true); await fold(0, false); out.left = open();
      await change(input("accent", "azul")); draw("advanced"); await pause(); out.mode = open();
      await change(input("language", "es")); out.language = open();
      for (const [at, value] of [[0, true], [1, true], [2, false]]) {
        const node = groups()[at]; node.open = value; node.emit("toggle", { target: node }); delete node.open; }
      await pause(); out.moved = open();
      render(null, root); draw("simple"); await pause(); out.again = open();
    """)
    assert out["left"] == [False, False, True] == out["mode"] == out["language"]
    assert out["moved"] == [True, True, False]                             # the page draws the fold, not only the browser
    assert out["again"] == [True, False, False]                            # opened anew, it starts as the first time


@needs_node
@pytest.mark.parametrize("path", [WARNING, SCOPE])
@pytest.mark.parametrize("lang", ["en", "es"])
def test_a_setting_that_cannot_be_read_opens_its_block_and_the_person_can_fold_it(path, lang):
    out = scene(r"""
      await waitUntil(() => alerts().length > 0, 5000, "the notice");
      out.open = open(); out.alerts = alerts();
      await fold(1, false); draw("advanced"); await pause(); out.folded = open();
      await fold(1, true);
      click(buttons().find((node) => /^(Read again|Volver a leer)$/.test(text(node)))); await pause(); out.again = open();
    """, broken=["GET " + path], lang=lang)
    assert out["open"] == [True, True, False]                              # criterion: change 4
    assert [where for _text, where in out["alerts"]] == [1]
    assert out["folded"] == [True, False, False]                           # the same error does not open it over and over
    assert out["again"] == [True, True, False]


@needs_node
@pytest.mark.parametrize("name, path, value", [("chain-quota-warning", WARNING, "accept_on_confirm"),
                                               ("chain-quota-accept-scope", SCOPE, "whole_chain")])
def test_a_save_that_fails_after_its_block_was_folded_opens_it(name, path, value):
    out = scene(f"const NAME = {json.dumps(name)}, VALUE = {json.dumps(value)}, PATH = {json.dumps(path)};" + r"""
      const inTime = globalThis.fetch;
      let release;
      globalThis.fetch = async (url, options = {}) => {   // the save waits in the air until it is let go
        if (options.method === "PUT") await new Promise((resolve) => { release = resolve; });
        return inTime(url, options);
      };
      await fold(1, true);
      for (const time of ["first", "second"]) {
        await change(input(NAME, VALUE)); await fold(1, false); out[time] = { saving: open() };
        release(); await waitUntil(() => alerts().length > 0, 5000, "the refusal"); await pause();
        Object.assign(out[time], { refused: open(), alerts: alerts() });
      }
    """, broken=["PUT " + path])
    for time in ("first", "second"):                                       # each new refusal opens it again
        assert out[time]["saving"] == [True, False, False], time
        assert out[time]["refused"] == [True, True, False], time
        assert out[time]["alerts"] == [["The setting was not saved. Try again.", 1]], time


@needs_node
def test_the_error_of_the_mode_is_always_in_view_because_the_mode_is_in_no_block():
    out = scene(r"""
      await change(all().find((node) => node.localName === "input" && node.type === "checkbox"));
      await waitUntil(() => alerts().length > 0, 5000, "the refusal"); out.alerts = alerts();
    """, broken=["POST /gui/api/settings/mode"])
    assert out["alerts"] == [["Could not change the mode. Try again.", -1]]


# --- the warning of a review ---------------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_warning_is_one_question_and_the_thresholds_are_folded_right_below(lang):
    out = scene(r"""
      const field = (name) => { let up = input(name, name.endsWith("scope") ? "one_step" : "ask"); while (up.localName !== "fieldset") up = up.parentNode; return up; };
      for (const name of ["chain-quota-warning", "chain-quota-accept-scope"]) {
        const box = field(name);
        const next = box.parentNode.childNodes.filter((node) => node.nodeType === 1);
        const more = next[next.indexOf(box) + 1];
        out[name] = { legend: text(all(box).find((node) => node.localName === "legend")), labels: all(box).filter((node) => node.localName === "label").map(text), tag: more.localName,
          open: isOpen(more), summary: text(more.childNodes[0]), more: text(more.childNodes[1]) };
      }
    """, lang=lang)
    warning, scope = out["chain-quota-warning"], out["chain-quota-accept-scope"]
    assert warning["legend"] == QUESTION[lang] and len(warning["labels"]) == 2 and "%" not in " ".join(warning["labels"]) and "agy" not in warning["legend"]
    for part in (warning, scope):
        assert part["tag"] == "details" and part["open"] is False
        assert part["summary"] == {"en": "More information", "es": "Más información"}[lang]
    asks, goes_on = {"en": ("If it asks you first", "If it goes on without asking"),
                     "es": ("Si te pregunta antes", "Si sigue sin preguntar")}[lang]
    for words in ("15 %", "10 %", "0 %", "Antigravity", asks, goes_on):
        assert words in warning["more"], words
    assert "0 %" in scope["more"]


# --- texts, links and sources --------------------------------------------------------------------------------------------------

def test_both_languages_have_the_same_keys_and_the_new_ones_differ():
    found = {}
    for lang in ("en", "es"):
        source = (I18N / lang / "customize.js").read_text(encoding="utf-8")
        found[lang] = dict(re.findall(r'^  "([^"]+)": "((?:[^"\\]|\\.)*)"', source, re.M))
    assert list(found["en"]) == list(found["es"])
    new = [key for key in found["en"] if key.startswith("customize.group_") or key in ("customize.mode_info", "customize.more_info")]
    assert len(new) == 8
    for key in new:
        assert found["en"][key] and found["es"][key] and found["en"][key] != found["es"][key], key
    for lang, word in (("en", "quota"), ("es", "cuota")):                  # what is in view says «usage» (glossary)
        for key in ("customize.chain_quota_warning", "customize.chain_quota_warning_legend", *new):
            assert word not in found[lang][key].lower(), (lang, key)


@needs_node
def test_the_links_that_lead_to_settings_still_open_it():
    out = run_node(f"""
      const {{ parseRoute }} = await import(__ROUTE__);
      const {{ CUSTOMIZE_HREF }} = await import({json.dumps((STATIC_DIR / "extensions" / "apps" / "add-agent-model.js").as_uri())});
      console.log(JSON.stringify([CUSTOMIZE_HREF, "#customize"].map((href) => parseRoute(href).section)));
    """)
    assert out == ["customize", "customize"]                               # criterion 3
    assert 'href="#customize"' in (JS / "pending.js").read_text(encoding="utf-8")
    assert 'navigate("customize")' in (JS / "shell.js").read_text(encoding="utf-8")


def test_the_sources_add_no_markup_from_text_and_no_inline_style():
    for name in ("customize.js", "customize-model.js", "limits-chip.js", "limits-chip-model.js"):
        source = (JS / name).read_text(encoding="utf-8")
        assert "innerHTML" not in source and " style=" not in source, name


# --- the chip of the sidebar ---------------------------------------------------------------------------------------------------

FULL = {"connections": [{"id": app, "kind": "executor", "checked_at": NOW, "quota": {
    "status": "ok", "windows": [{"window": "monthly", "used_percent": 100.0, "resets_at": "2026-12-31T00:00:00Z"}]}}
    for app in ("copilot_cli", "codex_cli", "claude_cli", "antigravity_cli")]}
SAYS = {"en": "100 % used (0 % left). Limit reached", "es": "100 % usado (queda 0 %). Límite alcanzado"}


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_ring_says_used_and_left_to_a_screen_reader(lang):
    out = run_scene(_draw("simple") + r"""
      console.log(JSON.stringify(byClass("limit-ring", one("limit-chip")).map((node) => node.getAttribute("aria-label"))));
    """, lang=lang, connections=FULL)
    assert out == [f"{name}: {SAYS[lang]}" for name in ("Copilot", "Codex", "Claude", "Antigravity")]


CHIP = r"""(() => {
  const chip = document.querySelector(".limit-chip"), value = document.querySelector(".limit-chip-rings"), side = document.getElementById("sidebar");
  const lines = [...value.querySelectorAll(".limit-ring")].map((ring) => ring.getBoundingClientRect());
  const names = [...value.querySelectorAll(".limit-chip-name")].map((name) => name.getBoundingClientRect());     // USO-T19
  // The rings and the names are whole when no box around them is narrower than they are: the chip, and every one up to the sidebar.
  const cut = [];
  for (let node = value; node && node !== side.parentElement; node = node.parentElement) {
    const box = node.getBoundingClientRect();
    if ([...lines, ...names].some((rect) => rect.left < box.left - 0.5 || rect.right > box.right + 0.5 || rect.top < box.top - 0.5 || rect.bottom > box.bottom + 0.5)) cut.push(node.className || node.localName);
  }
  const title = document.querySelector(".limit-chip-title");
  const controls = [...document.querySelectorAll(".side-footer button")].filter((node) => node.getClientRects().length && !node.closest("[hidden]") && !node.classList.contains("help-toggle"));
  const boxes = controls.map((node) => node.getBoundingClientRect());
  return { width: side.getBoundingClientRect().width, rings: lines.map((rect) => [Math.round(rect.width), Math.round(rect.height)]), cut, lines: new Set(lines.map((rect) => Math.round(rect.top))).size,
    names: [names.length, new Set(names.map((rect) => Math.round(rect.left))).size],
    titleCut: title.scrollWidth - title.clientWidth,
    rows: new Set(boxes.map((box) => Math.round((box.top + box.bottom) / 2))).size, small: Math.min(...boxes.map((box) => box.height)), footer: document.querySelector(".side-footer").scrollWidth - document.querySelector(".side-footer").clientWidth,
    overlap: boxes.some((a, i) => boxes.some((b, j) => i < j && a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5)),
    chip: chip.getBoundingClientRect().height };
})()"""


@needs_node
@needs_edge
def test_the_chip_cuts_no_ring_at_200_240_and_320_pixels_of_sidebar_in_edge(tmp_path):
    pages = {f"{mode}-{lang}-{tips}": run_scene(_draw(mode) + SERIALIZE + r"""
        console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
      """, mode=mode, lang=lang, connections=FULL, stored={"multiagent.gui.help-mode": tips})["html"]
             for mode in ("simple", "advanced") for lang in ("en", "es") for tips in ("off", "on")}
    stored = tmp_path / "pages.json"
    stored.write_text(json.dumps(pages), encoding="utf-8")
    cases = _run_edge(f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(stored))}, "utf8"));
      await resize(1280, 800);
      for (const name of Object.keys(pages)) for (const width of [200, 240, 264, 320]) {{
        await load(pages[name], ".side-footer");
        await evaluate(`document.querySelector(".app").style.setProperty("--side-w", "${{width}}px")`);
        cases.push({{ name, asked: width, ...(await evaluate({json.dumps(CHIP)})) }});
      }}
    """, tmp_path)
    assert len(cases) == 32
    for case in cases:                                                     # criterion 2
        assert case["width"] == case["asked"] and case["rings"] == [[18, 18]] * 4, case
        assert case["cut"] == [] and case["titleCut"] <= 0, case
        assert case["lines"] == 2 and case["names"] == [4, 2], case            # USO-T19: with their names, two per line
        if case["asked"] >= 264 and case["name"].startswith("simple") and case["name"].endswith("-off"):
            assert case["rows"] <= 2, case                                 # four apps with their names take at most a row over «Ajustes» and «?»
        # With the help always in view the footer already overflowed by 1 px before this card (the «?» of its last control).
        assert case["small"] >= 44 and case["footer"] <= (1 if case["name"].endswith("-on") else 0) and case["overlap"] is False, case


# --- the real screen in Edge -----------------------------------------------------------------------------------------------------

@needs_node
@needs_edge
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_settings_fits_a_phone_and_the_keyboard_goes_through_the_blocks_in_order_in_edge(tmp_path, mode):
    data = {WARNING: {"mode": "ask"}, SCOPE: {"mode": "one_step"},
            "/gui/api/session": {"mode": mode, "mock": False, "instance_label": ""}}
    cases = run_app(r"""
      const folds = `[...document.querySelectorAll(".customize-group")].map((node) => node.open)`;
      const active = `(() => { const el = document.activeElement; const group = el.closest(".customize-group");
        return { block: group ? [...document.querySelectorAll(".customize-group")].indexOf(group) : el.closest(".customize") ? -1 : -2,
          summary: el.matches(".customize-group > summary"), reset: /^(Reset|Restablecer)$/.test(el.textContent.trim()) }; })()`;
      for (const lang of ["en", "es"]) for (const width of [390, 1280]) {
        await show("customize", width, lang);
        const start = await evaluate(folds);
        const closed = await audit({ targets: width <= 600 });
        // From the checkbox of the mode to «Reset», with Tab; each title is opened with Enter when the focus gets there.
        await evaluate(`document.querySelector('.customize input[type="checkbox"]').focus()`);
        const path = [];
        for (let i = 0; i < 90; i++) {
          const now = await evaluate(active);
          path.push(now);
          if (now.reset || now.block === -2) break;
          if (now.summary && !(await evaluate(folds))[now.block]) await key("Enter");
          await key("Tab");
        }
        const opened = await evaluate(folds);
        await evaluate(`document.querySelectorAll(".customize details").forEach((node) => { node.open = true; })`); await sleep(200);
        const all = await audit({ targets: width <= 600 });
        cases.push({ lang, width, start, opened, closed, all, path });
      }
    """, tmp_path, data=data, timeout=400)
    assert len(cases) == 4
    for case in cases:
        where = (case["lang"], case["width"])
        assert case["start"] == [True, False, False] and case["opened"] == [True, True, True], where
        for look in (case["closed"], case["all"]):
            assert look["noName"] == [] and look["small"] == [], (where, look)
            assert look["overflow"] <= 0 and look["containers"] == [] and look["wide"] == [], (where, look)
        blocks = [step["block"] for step in case["path"]]
        assert blocks[0] == -1 and case["path"][-1]["reset"] is True, (where, blocks)
        inside = [block for block in blocks if block >= 0]
        assert inside == sorted(inside) and set(inside) == {0, 1, 2}, (where, blocks)     # criterion 4
        assert [step["block"] for step in case["path"] if step["summary"]] == [0, 1, 2], (where, blocks)


@needs_node
@needs_edge
def test_a_real_fold_stays_and_a_setting_that_cannot_be_read_opens_it_in_edge(tmp_path):
    # The scope answers no known option, which is a read that failed; the warning reads well.
    cases = run_app(r"""
      const folds = `[...document.querySelectorAll(".customize-group")].map((node) => node.open)`;
      await show("customize", 390, "en");
      const start = await evaluate(folds);
      const notice = await evaluate(`(() => { const node = document.querySelector('.customize-group [role="status"]'); return node && node.getClientRects().length > 0 && node.checkVisibility(); })()`);
      await press(".customize-group:nth-of-type(2) > summary"); await sleep(200);
      const folded = await evaluate(folds);
      await press(".customize-group:nth-of-type(3) > summary"); await sleep(200);
      await press('.customize input[name="accent"][value="verde"]'); await sleep(200);
      const after = await evaluate(folds);
      await press('.customize input[name="language"][value="es"]'); await sleep(200);
      cases.push({ start, notice, folded, after, language: await evaluate(folds) });
    """, tmp_path, data={WARNING: {"mode": "ask"}, SCOPE: {"mode": "something_else"}})
    assert cases == [{"start": [True, True, False], "notice": True, "folded": [True, False, False],
                      "after": [True, False, True], "language": [True, False, True]}]
