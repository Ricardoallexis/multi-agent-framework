# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""USO-T19: which ring is which app, and plain app names in simple mode. Synthetic payloads only; nothing starts an app or reads a quota.

The page runs in Node over a fake DOM (skipped without it); the width of the bars runs in Edge (MAF_EDGE=1)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_gui9_launch import DOM_PRELUDE
from tests.test_ofa_t19 import CODEX, kit as office_chat
from tests.test_ux_t01a import _draw as shell, run_scene as run_shell
from tests.test_ux_t08 import run_coordinator

JS = STATIC_DIR / "js"
APPS = STATIC_DIR / "extensions" / "apps"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

NAMES = {"claude_cli": "Claude", "codex_cli": "Codex", "copilot_cli": "Copilot", "antigravity_cli": "Antigravity"}
TODAY = {"claude_cli": "Claude Code", "codex_cli": "Codex CLI", "copilot_cli": "GitHub Copilot CLI", "antigravity_cli": "Antigravity (agy)",
         "codex_acp": "Codex ACP"}
LIVE = {"en": "Codex live", "es": "Codex en vivo"}
# The words simple mode does not use. The texts below keep them because only advanced mode shows them, each with a plain twin for simple mode.
WORDS = re.compile(r"\bCLI\b|\bagy\b")
ADVANCED_ONLY = {
    "ext.apps.discovery.scope_places": "ext.apps.discovery.scope", "ext.apps.tab.apps.advanced": "ext.apps.tab.apps.simple",
    **{key: key + "_simple" for key in ("ext.apps.agy_notice", "ext.apps.acp.transport_cli", "ext.apps.acp.choose_cli", "thread.acp.choose_cli")}}
# «ACP» and «command line» neither. These keep them: each one is on a screen or a form of advanced mode, or names Codex as advanced mode does.
MORE_WORDS = re.compile(r"\bACP\b|[Cc]ommand[ -]line|línea de (?:comandos|órdenes)")
ADVANCED_SCREENS = {
    "help.evaluation.section", "help.teams.section",                         # the sections «Evaluation» and «Teams»
    "help.apps.executors",                                                   # the tabs of «Apps and agents»
    "ext.apps.agents.note", "help.apps.agent_program", "help.apps.agent_check", "help.apps.agent_note",   # the form of an own agent
    "ext.apps.recipe.title", "help.apps.recipe_add",                         # the form of a new app
    "ext.apps.acp.unavailable", "thread.acp.unavailable", "thread.acp.title", "thread.acp.messages.aria", "thread.acp.running", "thread.acp.start.title",
    *("thread.acp.reason." + reason for reason in ("acp_activation_required", "executor_paused_changed", "executor_stopped_by_person"))}


def uri(path) -> str:
    return json.dumps(path.as_uri())


def run_node(script: str):
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60,
                          env={**os.environ, "TZ": "UTC"})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def app(identifier: str, *windows) -> dict:
    return {"id": identifier, "quota": {"windows": [dict(zip(("window", "used_percent", "group"), window)) for window in windows]}}


FOUR = [app("codex_cli", ("five_hour", 73), ("weekly", 12)), app("claude_cli", ("weekly", 5)), app("copilot_cli", ("monthly", 64)),
        app("antigravity_cli", ("five_hour", 30, "Gemini"), ("five_hour", 80, "Claude and GPT"))]


def draw(lang: str, connections: list, mode: str = "simple") -> dict:
    """The real chip with its panel: what is seen in each part, and what a screen reader gets from the chip."""
    return run_node(DOM_PRELUDE + f"""
      const {{ setLanguage }} = await import({uri(JS / "i18n.js")});
      const {{ setCurrentMode }} = await import({uri(JS / "gui-mode.js")});
      const {{ LimitsChip }} = await import({uri(JS / "limits-chip.js")});
      const {{ render, html }} = await import({uri(STATIC_DIR / "vendor" / "htm-preact-standalone.module.js")});
      const connections = {json.dumps(connections)};
    """ + f"setCurrentMode({json.dumps(mode)}); setLanguage({json.dumps(lang)});" + r"""
      document.addEventListener = () => {}; document.removeEventListener = () => {};
      let read = false;
      globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => { read = true; return { connections }; } });
      const root = document.createElement("div");
      render(html`<${LimitsChip} />`, root);
      await waitUntil(() => read, 5000, "the reading");
      await new Promise((resolve) => setTimeout(resolve, 60));
      const by = (name, scope = root) => allElements(scope).filter((node) => hasClass(node, name));
      const seen = (node) => node.nodeType === 3 ? node.textContent : node.localName === "svg" ? "" : (node.childNodes || []).map(seen).join(" ");
      // The accessible words of a node: a named drawing says its label, and what is hidden from a screen reader says nothing.
      const said = (node) => {
        if (node.nodeType === 3) return node.textContent;
        if (node.getAttribute && node.getAttribute("aria-hidden") === "true") return "";
        if (node.localName === "svg") return node.getAttribute("aria-label") || "";
        return (node.childNodes || []).map(said).join(" ");
      };
      const tidy = (text) => text.replace(/\s+/g, " ").trim();
      const chip = by("limit-chip")[0];
      const rings = by("limit-chip-app", chip).map((box) => { const ring = by("limit-ring", box)[0], name = by("limit-chip-name", box)[0];
        return { id: ring.getAttribute("data-app"), name: name.textContent, full: hasClass(ring, "full"),
          dash: by("limit-ring-value", ring)[0]?.getAttribute("stroke-dasharray") ?? null }; });
      const bars = by("quota-window").map((row) => ({ seen: tidy(seen(row)), said: tidy(said(row)),
        value: Number(allElements(row).find((node) => node.localName === "progress").value),
        label: allElements(row).find((node) => node.localName === "progress").getAttribute("aria-label") }));
      console.log(JSON.stringify({ seen: tidy(seen(chip)), said: tidy(said(chip)), rings, bars, titles: by("quota-title").map((node) => tidy(seen(node))),
        icon: allElements(chip).filter((node) => node.localName === "svg").length }));
      render(null, root);
    """)


# --- the chip below, in the bar ----------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("lang,title,used,left", [("en", "Usage limits", "used", "left"), ("es", "Límites de uso", "usado", "queda")])
def test_four_apps_have_their_name_beside_their_ring_and_no_percentage(lang, title, used, left, mode):
    out = draw(lang, FOUR, mode)
    assert [(ring["id"], ring["name"]) for ring in out["rings"]] == [(row["id"], NAMES[row["id"]]) for row in FOUR]
    assert out["seen"] == f"{title} Codex Claude Copilot Antigravity" and "%" not in out["seen"]
    # What a ring measures is what it was: the most-used window; in Antigravity, the group with the most room.
    assert [ring["dash"] for ring in out["rings"]] == ["73 100", "5 100", "64 100", "30 100"]
    # A screen reader gets each app once, with its figures, and not again from the name that is seen.
    assert all(out["said"].count(name) == 1 for name in NAMES.values())
    assert f"Codex: 73 % {used}" in out["said"] and left in out["said"]


@needs_node
def test_one_app_has_one_ring_and_none_keeps_only_the_title():
    one = draw("en", FOUR[:1])
    assert [ring["name"] for ring in one["rings"]] == ["Codex"] and one["seen"] == "Usage limits Codex"
    none = draw("es", [app("claude_cli"), {"id": "gemini", "quota": None}])
    assert none["rings"] == [] and none["bars"] == [] and none["seen"] == "Límites de uso" and none["icon"] == 1


def test_the_names_go_two_per_line_and_are_never_cut():
    css = (STATIC_DIR / "panels.css").read_text(encoding="utf-8")
    rings, name = (re.search(re.escape(selector) + r" \{([^}]*)\}", css)[1] for selector in (".limit-chip-rings", ".limit-chip-name"))
    assert "grid-template-columns: repeat(2, max-content)" in rings
    assert "white-space: nowrap" in name and "ellipsis" not in name and "overflow" not in name


# --- the panel ---------------------------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang,used", [("en", "used"), ("es", "usado")])
def test_every_bar_of_the_panel_shows_its_percentage_once(lang, used):
    out = draw(lang, FOUR)
    assert out["titles"] == ["Codex", "Claude", "Copilot", "Antigravity"]
    assert [bar["value"] for bar in out["bars"]] == [73, 12, 5, 64, 30, 80]
    for bar in out["bars"]:
        assert bar["seen"].endswith(f"{bar['value']} % {used}") and f"{bar['value']} % {used}" in bar["label"]
        assert bar["said"] == ""                                             # the bar already says it with its app and window


@needs_node
@pytest.mark.parametrize("lang,reached", [("en", "Limit reached"), ("es", "Límite alcanzado")])
def test_a_used_up_limit_says_what_it_said_before_in_place_of_the_percentage(lang, reached):
    out = draw(lang, [app("codex_cli", ("five_hour", 100), ("weekly", 40))])
    assert out["rings"] == [{"id": "codex_cli", "name": "Codex", "full": True, "dash": "100 100"}] and "%" not in out["seen"]
    full, week = out["bars"]
    assert full["seen"].endswith(reached) and "%" not in full["seen"] and "40 %" in week["seen"] and reached not in week["seen"]


def test_a_bar_has_its_own_line_under_its_name_and_its_figure():
    css = (STATIC_DIR / "panels.css").read_text(encoding="utf-8")
    window, bar, name, used, limit = (re.search(r"^" + re.escape(selector) + r" \{([^}]*)\}", css, re.MULTILINE)[1] for selector in (
        ".quota-window", ".quota-row .limit-bar", ".quota-window-name", ".quota-window-used", ".quota-limit"))
    assert "display: flex" in window and "flex-wrap: wrap" in window and "grid" not in window
    assert "order: 1" in bar and "width: 100%" in re.search(r"^\.limit-bar \{([^}]*)\}", css, re.MULTILINE)[1]
    assert "margin-left: auto" in used and "margin-left: auto" in limit                  # at the right, also alone in its line
    assert not [text for text in (name, used, limit) if "ellipsis" in text or "overflow:" in text]


# What the open panel measures: the bar, and every text against the panel, the bar and the other text.
PANEL = r"""(() => {
  const pop = document.querySelector(".limits-popover"), box = (node) => node.getBoundingClientRect(), p = box(pop);
  const words = (node) => { const range = document.createRange(); range.selectNodeContents(node); return range.getBoundingClientRect(); };
  const meet = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5;
  const inside = (rect) => rect.width > 0 && rect.left >= p.left && rect.right <= p.left + pop.clientLeft + pop.clientWidth + 0.5;
  return { side: box(document.getElementById("sidebar")).width, overflow: pop.scrollWidth - pop.clientWidth,
    rows: [...pop.querySelectorAll(".quota-window")].map((row) => {
      const name = row.querySelector(".quota-window-name"), figure = row.querySelector(".quota-window-used, .quota-limit");
      const bar = box(row.querySelector(".limit-bar")), n = words(name), f = words(figure);
      return { name: name.textContent, figure: figure.textContent, bar: bar.width, row: box(row).width, inside: inside(n) && inside(f) && inside(bar),
        cut: [name, figure].some((node) => node.scrollWidth > node.clientWidth), meet: meet(n, f) || meet(n, bar) || meet(f, bar),
        under: bar.top >= Math.max(n.bottom, f.bottom) - 2, right: box(row).right - f.right, beside: n.right <= f.left && n.top < f.bottom && f.top < n.bottom };
    }) };
})()"""


@needs_node
@needs_edge
def test_a_bar_is_wide_and_no_text_is_cut_at_220_and_264_pixels_of_sidebar_in_edge(tmp_path):
    now = datetime.now().astimezone()
    today, later = now.replace(hour=23, minute=59, second=59).isoformat(), (now + timedelta(days=3)).isoformat()
    row = lambda identifier, *windows: {"id": identifier, "kind": "executor", "quota": {"windows": [  # noqa: E731
        dict(zip(("window", "used_percent", "resets_at", "group"), window)) for window in windows]}}
    connections = {"connections": [
        row("codex_cli", ("five_hour", 100, today), ("weekly", 100, later)), row("claude_cli", ("five_hour", 73), ("weekly", 12.5), ("model_weekly", 100, later)),
        row("copilot_cli", ("monthly", 100)), row("antigravity_cli", ("five_hour", 30, None, "Gemini Models"), ("weekly", 99.5, None, "Claude and GPT models"))]}
    pages = {f"{mode}-{lang}": run_shell(shell(mode) + SERIALIZE + r"""
        click(one("limit-chip")); await pause(80);
        console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
      """, mode=mode, lang=lang, connections=connections)["html"] for mode in ("simple", "advanced") for lang in ("en", "es")}
    stored = tmp_path / "pages.json"
    stored.write_text(json.dumps(pages), encoding="utf-8")
    cases = _run_edge(f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(stored))}, "utf8"));
      await resize(1280, 800);
      for (const name of Object.keys(pages)) for (const width of [220, 264]) {{
        await load(pages[name], ".limits-popover");
        await evaluate(`document.querySelector(".app").style.setProperty("--side-w", "${{width}}px")`);
        cases.push({{ lang: name.split("-")[1], asked: width, ...(await evaluate({json.dumps(PANEL)})) }});
      }}
    """, tmp_path)
    assert len(cases) == 8
    for case in cases:
        assert case["side"] == case["asked"] and case["overflow"] <= 0 and len(case["rows"]) == 8, case
        back = "Back at 23:59" if case["lang"] == "en" else "Vuelve a las 23:59"
        assert case["rows"][0]["figure"] == back and case["rows"][5]["figure"] in ("Limit reached", "Límite alcanzado"), case
        for item in case["rows"]:
            assert item["bar"] >= 90 and abs(item["bar"] - item["row"]) <= 0.5, (case["asked"], item)
            assert item["inside"] and not item["cut"] and not item["meet"] and item["under"], (case["asked"], item)
            assert abs(item["right"]) <= 1, (case["asked"], item)
            if item["figure"].endswith(("used", "usado")):
                assert item["beside"], (case["asked"], item)                     # the name at the left and its figure at the right


# --- the names ---------------------------------------------------------------------------------------------------------------

def catalogs() -> dict:
    """Every text of the GUI, by language and key: the catalogs, those of the extensions and the help."""
    sources = ([("both", path) for path in sorted(STATIC_DIR.glob("extensions/*/i18n.js"))]
               + [(lang, path) for lang in ("en", "es") for path in sorted((STATIC_DIR / "i18n" / lang).glob("*.js"))])
    helps = [*sorted(STATIC_DIR.glob("extensions/*/help.js")), *sorted(JS.glob("help-text-*.js"))]
    return run_node("const out = { en: {}, es: {} };" + "".join(
        f"\n{{ const texts = (await import({uri(path)})).default;" +
        (" Object.assign(out.en, texts.en); Object.assign(out.es, texts.es); }" if lang == "both" else f" Object.assign(out.{lang}, texts); }}")
        for lang, path in sources) + "".join(
        f"\nfor (const [key, entry] of Object.entries((await import({uri(path)})).HELP)) out.en['help.' + key] = entry;" for path in helps)
        + "\nconsole.log(JSON.stringify(out));")


@needs_node
def test_no_text_of_simple_mode_says_cli_or_agy():
    texts = catalogs()
    for lang in ("en", "es"):
        assert len(texts[lang]) > 3000
        found = {key for key, value in texts[lang].items() if WORDS.search(json.dumps(value, ensure_ascii=False))}
        assert found == set(ADVANCED_ONLY), lang
        for key, plain in ADVANCED_ONLY.items():
            assert texts[lang][plain] and not WORDS.search(texts[lang][plain]), plain


@needs_node
def test_a_text_kept_for_advanced_mode_is_always_chosen_by_the_mode():
    code = {path: path.read_text(encoding="utf-8") for path in [*JS.glob("*.js"), *STATIC_DIR.glob("extensions/*/*.js")] if path.name != "i18n.js"}
    for key, plain in ADVANCED_ONLY.items():
        uses = [line for text in code.values() for line in text.splitlines() if f'"{key}"' in line]
        assert uses, key
        if plain.endswith("_simple"):
            assert all(f'modeKey("{key}"' in line for line in uses), key
    assert run_node(f"""
      const {{ modeKey, setCurrentMode }} = await import({uri(JS / "gui-mode.js")});
      const simple = modeKey("a.b"); setCurrentMode("advanced");
      console.log(JSON.stringify([simple, modeKey("a.b"), modeKey("a.b", "simple")]));
    """) == ["a.b_simple", "a.b", "a.b_simple"]


@needs_node
def test_acp_and_the_command_line_are_only_in_what_advanced_mode_shows():
    texts = catalogs()
    for lang in ("en", "es"):
        assert {key for key, value in texts[lang].items() if MORE_WORDS.search(json.dumps(value, ensure_ascii=False))} == ADVANCED_SCREENS, lang
    for section in ("evaluation", "teams"):
        assert re.search(rf'id: "{section}",[^\n]*mode: "advanced"', (JS / "main.js").read_text(encoding="utf-8")), section


@needs_node
@pytest.mark.parametrize("lang,agent,alone,word", [
    ("en", "ive conversation with the agent", "Nothing else starts by itself.", "transport"),
    ("es", "onversación en vivo con el agente", "Nada más empieza solo.", "transporte")])
def test_the_help_of_the_live_conversation_is_plain_and_true_in_both_modes(lang, agent, alone, word):
    topics = {key.rsplit(".", 1)[1]: entry for key, entry in catalogs()[lang].items() if key.startswith("help.acp_thread.")}
    assert set(topics) == {"section", "cancel", "text", "send", "approvals", "start_text", "start", "cli", "delete"}   # approvals: SEC-T22
    assert agent in topics["section"]["title"] and agent in topics["start"]["hint"] and topics["send"]["more"][1] == alone
    for name, entry in topics.items():
        lines = [entry["title"], entry["hint"], *entry["more"]]
        assert not [line for line in lines if WORDS.search(line) or MORE_WORDS.search(line) or word in line or "Codex" in line], name
        # The limits of every help topic.
        assert len(entry["hint"]) <= 110 and 2 <= len(entry["more"]) <= 4 and all(len(line) <= 220 for line in entry["more"]), name


def test_the_long_names_are_written_only_where_advanced_mode_reads_them():
    names = re.compile(r'"(?:Antigravity \(agy\)|(?:GitHub )?Copilot CLI|Codex CLI|Claude CLI|Claude Code)"')
    found = {path.relative_to(STATIC_DIR).as_posix() for path in STATIC_DIR.rglob("*.js") if names.search(path.read_text(encoding="utf-8"))}
    assert found == {"extensions/apps/model.js", "extensions/apps/discovery-model.js"}


ROW = {"kind": "executor", "measured": True, "installed": True, "session": "signed_in", "available": False, "reason": "disabled", "missing_step": "enable"}


def cards(lang: str, mode: str, **fields) -> dict:
    """The cards of «Apps and agents» for the five ways of use, all of them in the state of `fields`."""
    rows = [{**ROW, **fields, "id": identifier} for identifier in (*NAMES, "codex_acp")]
    return run_node(f"""
      const {{ setLanguage }} = await import({uri(JS / "i18n.js")});
      const {{ setCurrentMode }} = await import({uri(JS / "gui-mode.js")});
      const m = await import({uri(APPS / "model.js")});
      setLanguage({json.dumps(lang)}); setCurrentMode({json.dumps(mode)});
      const view = m.buildAppsView({{ connections: {json.dumps(rows)} }}, null, {json.dumps(mode)},
        {{ executors: {json.dumps([{"id": row["id"], "state": "ready"} for row in rows])} }}, true);
      const texts = (item) => [item.label, item.simpleState, item.chip?.label, ...Object.values(item.action || {{}}), ...(item.acp?.facts || []).flatMap((fact) => [fact.label, fact.value])]
        .filter((value) => typeof value === "string");
      console.log(JSON.stringify({{ labels: Object.fromEntries(view.executors.map((item) => [item.id, item.label])),
        texts: Object.fromEntries(view.executors.map((item) => [item.id, texts(item)])),
        catalog: Object.fromEntries((view.installCatalog || []).map((item) => [item.id, item.label])) }}));
    """)


STATES = [{}, {"installed": False, "session": "unknown", "reason": "not_installed", "missing_step": "install"},
          {"session": "signed_out", "reason": "session_missing", "missing_step": "session"},
          {"notice_accepted": False, "reason": "notice_not_accepted"}, {"compatible": False, "reason": "acp_probe_required", "missing_step": "probe"}]


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("fields", STATES)
def test_simple_mode_calls_each_app_by_its_name_and_tells_the_live_conversation_apart(lang, fields):
    out = cards(lang, "simple", **fields)
    assert out["labels"] == {**NAMES, "codex_acp": LIVE[lang]} and len(set(out["labels"].values())) == 5
    for identifier, texts in out["texts"].items():
        assert texts and not [text for text in texts if WORDS.search(text) or "ACP" in text or "{" in text], identifier
    assert not [text for text in out["texts"]["codex_acp"] if "transport" in text.lower()]
    assert all(label == out["labels"][identifier] for identifier, label in out["catalog"].items() if identifier in out["labels"])


@needs_node
@pytest.mark.parametrize("fields", STATES)
def test_advanced_mode_keeps_the_name_of_each_program(fields):
    out = cards("en", "advanced", **fields)
    assert out["labels"] == TODAY
    assert not [text for texts in out["texts"].values() for text in texts if "{" in text]
    assert {"Default transport", "CLI"} <= set(out["texts"]["codex_acp"])     # as today


@needs_node
@pytest.mark.parametrize("lang,title,start,unavailable,choose", [
    ("en", "Codex chat", "New conversation with Codex", "Live conversation unavailable", "Use the installed app"),
    ("es", "Conversación con Codex", "Nueva conversación con Codex", "Conversación en vivo no disponible", "Usar la app instalada")])
def test_the_live_conversation_speaks_of_codex_in_simple_mode_and_an_own_agent_keeps_its_name(lang, title, start, unavailable, choose):
    out = run_node(f"""
      const {{ setLanguage, t }} = await import({uri(JS / "i18n.js")});
      const {{ modeKey }} = await import({uri(JS / "gui-mode.js")});
      const thread = await import({uri(JS / "thread-model.js")});
      const acp = await import({uri(APPS / "acp-model.js")});
      setLanguage({json.dumps(lang)});
      const codex = thread.acpWho("", null), own = thread.acpWho("my-agent", {{ agents: [{{ id: "my-agent", name: "My agent" }}] }});
      const reasons = ["acp_unavailable", "acp_activation_required", "acp_probe_required", "acp_area_required", "acp_session_limit", "executor_paused_changed", "executor_stopped_by_person"];
      const failures = reasons.flatMap((reason) => {{
        const chat = thread.acpStartFailure({{ status: 409, details: {{ reason }} }}), card = acp.startFailure({{ status: 409, details: {{ reason }} }});
        return [t(chat.titleKey), t(chat.textKey), card.title, card.text];
      }});
      console.log(JSON.stringify({{ title: thread.acpText("thread.acp.title", codex), start: thread.acpText("thread.acp.start.title", codex),
        own: thread.acpText("thread.acp.title", own), gone: thread.acpText("thread.acp.title", thread.acpWho("gone", null)),
        failures, choose: [t(modeKey("thread.acp.choose_cli")), t(modeKey("ext.apps.acp.choose_cli"))] }}));
    """)
    assert out["title"] == title and out["start"] == start and "My agent" in out["own"] and "Codex" not in out["own"] + out["gone"]
    assert out["choose"] == [choose, choose] and set(out["failures"][0::2]) == {unavailable}
    assert not [text for text in out["failures"] if WORDS.search(text) or "Codex ACP" in text or "{" in text]


@needs_node
def test_a_person_may_still_type_agy():
    out = run_node(f"""
      const chat = await import({uri(JS / "new-session-model.js")});
      const picker = await import({uri(JS / "model-picker-model.js")});
      const apps = [{{ id: "codex_cli", label: "Codex", models: ["m1"], enabled: true }}, {{ id: "antigravity_cli", label: "Antigravity", models: ["m2"], enabled: true }}];
      const ask = (text) => chat.reviewRequest(text, apps, {{ executorId: "codex_cli", model: "m1" }});
      const found = (query) => picker.pickerGroups({{ connections: apps.map((row) => ({{ ...row, kind: "executor", available: true }})) }}, null, query).apps.map((item) => item.label);
      console.log(JSON.stringify({{ command: ask("que lo revise agy"), name: ask("que lo revise Antigravity"), found: [found("agy"), found("antigrav"), found("codex")] }}));
    """)
    assert out["command"] == out["name"] and "antigravity_cli" in json.dumps(out["command"])
    assert out["found"] == [["Antigravity"], ["Antigravity"], ["Codex"]]


# --- the model and the effort ------------------------------------------------------------------------------------------------

@needs_node
def test_the_control_says_what_the_model_and_the_effort_are():
    texts = catalogs()
    for lang, words in (("en", ("The model is who answers", "the effort is how much it thinks first", "slower", "uses more")),
                        ("es", ("El modelo es quién responde", "el esfuerzo, cuánto piensa antes", "más lento", "gasta más"))):
        # The line of the control, and the help behind its «?»: a phone hides the first one.
        for line in (texts[lang]["new_session.effort_help"], texts[lang]["help.chat.executor_launch"]["more"][1]):
            assert all(word in line for word in words), line
    assert 't(modeKey("new_session.effort_help"))' in (JS / "effort-control.js").read_text(encoding="utf-8")


# Every explanation of the effort in `scope`, and whether the first one is above the levels of «Auto».
EXPLAINED = r"""
  const explained = (scope) => { const nodes = allElements(scope), said = nodes.filter((node) => hasClass(node, "ns-effort-help"));
    return { said: said.map((node) => node.textContent), above: nodes.indexOf(said[0]) < nodes.findIndex((node) => hasClass(node, "ns-auto-efforts")) }; };
"""


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_the_effort_of_auto_is_explained_once_in_the_menu_of_the_coordinator(mode):
    out = run_coordinator(EXPLAINED + """
      const on = explained(root); click(sw()); await settle();
      console.log(JSON.stringify({ on, off: explained(root).said }));
    """, mode=mode)
    assert out == {"on": {"said": [catalogs()["en"]["new_session.effort_help" + ("_simple" if mode == "simple" else "")]], "above": True}, "off": []}


@needs_node
def test_the_effort_of_auto_is_explained_once_in_the_menu_of_an_office():
    out = office_chat(EXPLAINED + """
      await open(2, "#new/office/bakery", { mode: "advanced" });
      await waitUntil(() => whoName().startsWith("Codex"), 5000, "the only app");
      await choose("Texto de ejemplo"); click(chip()); await pause();
      const on = explained(menu()); click(byClass("switch", menu())); await pause(100);
      const off = explained(menu()).said;
      if (opened()) { click(chip()); await pause(); }
      await choose("Codex"); if (!opened()) { click(chip()); await pause(); }
      console.log(JSON.stringify({ on, off, app: explained(menu()).said }));
    """, options=[{**CODEX, "efforts": ["low", "medium", "high"]}])
    help_text = catalogs()["es"]["new_session.effort_help"]
    # An app chosen there has its own levels with the same line, so it is never there twice.
    assert out == {"on": {"said": [help_text], "above": True}, "off": [], "app": [help_text]}
