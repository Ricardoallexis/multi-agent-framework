# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T42: one word for each thing. In simple mode nothing a person reads says «thread», «coordinator» or «coordination» (nor «hilo»,
«coordinador» or «coordinación»): a thread is a conversation, and who receives a request and shares it out is the office itself, with the same
name in its chat, in Offices and in the floor plan. The help of the effort begins by saying what the app is and what the model is.

The tests walk every text of every catalog, not a list of keys: a text that says one of those words needs a clean twin for simple mode
(`<key>_simple`), and whoever draws it has to choose the twin. So a card that brings one of those words later is told here.
`fixtures/ux_t42_advanced_texts.json` keeps the texts of advanced mode as they were before this card."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

import pytest

from multiagent.gui import STATIC_DIR
from tests.test_gui9_launch import DOM_PRELUDE

JS = STATIC_DIR / "js"
EXTENSIONS = STATIC_DIR / "extensions"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
ADVANCED = json.loads((Path(__file__).parent / "fixtures" / "ux_t42_advanced_texts.json").read_text(encoding="utf-8"))
LANGS = ("en", "es")
WORDS = re.compile(r"(?<!\w)(?:hilos?|coordinador(?:es|as?)?|coordinaci[oó]n(?:es)?|threads?|coordinators?|coordination)(?!\w)", re.IGNORECASE)
# A text that is read only in a view of the advanced mode, with the line of the code that keeps the view out of simple mode.
ADVANCED_ONLY = {"agent_tree.kind.thread": (JS / "main.js", 'visibleIn(tree ? { mode: "advanced" }')}
WHAT_IS_WHAT = {
    "en": "The app is the program; the model is the engine it uses to answer. If in doubt, keep the one already chosen.",
    "es": "La app es el programa; el modelo es el motor que usa para responder. Si dudas, deja el que viene elegido.",
}
OFFICE = {"en": "The office", "es": "La oficina"}
WHOLE_OFFICE = {"en": "The whole office", "es": "Toda la oficina"}


def uri(*parts: str) -> str:
    return json.dumps(STATIC_DIR.joinpath(*parts).as_uri())


def run_node(body: str) -> dict:
    result = subprocess.run([NODE, "--input-type=module", "-"], input=body, capture_output=True, text=True, encoding="utf-8",
                            timeout=90, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def flat(value) -> list[str]:
    """Every text inside a text or a help entry { title, hint, more }."""
    if isinstance(value, str):
        return [value]
    items = value if isinstance(value, list) else list(value.values()) if isinstance(value, dict) else []
    return [text for item in items for text in flat(item)]


def says(value) -> bool:
    return any(WORDS.search(text) for text in flat(value))


@lru_cache(maxsize=1)
def catalogs() -> dict:
    """{lang: {key: text or help entry}}: what the page has for each language. The help of topic «x» is `help.x` in both; in English most
    of it lives in js/help-text-*.js and in the help.js of each extension."""
    extensions = [folder.name for folder in sorted(EXTENSIONS.iterdir()) if (folder / "i18n.js").is_file()]
    helped = [folder.name for folder in sorted(EXTENSIONS.iterdir()) if (folder / "help.js").is_file()]
    files = [path.name for path in sorted((STATIC_DIR / "i18n" / "en").glob("*.js"))]
    assert files == [path.name for path in sorted((STATIC_DIR / "i18n" / "es").glob("*.js"))]
    return run_node(f"""
      const base = {json.dumps(STATIC_DIR.as_uri())};
      const out = {{ en: {{}}, es: {{}} }}, help = {{}};
      const add = (entries) => {{ for (const [topic, entry] of Object.entries(entries)) help["help." + topic] = entry; }};
      add((await import(base + "/js/help-text.js")).HELP);
      for (const name of {json.dumps(helped)}) add((await import(`${{base}}/extensions/${{name}}/help.js`)).HELP);
      Object.assign(out.en, help);
      for (const lang of ["en", "es"]) for (const file of {json.dumps(files)}) Object.assign(out[lang], (await import(`${{base}}/i18n/${{lang}}/${{file}}`)).default);
      for (const name of {json.dumps(extensions)}) {{
        const own = (await import(`${{base}}/extensions/${{name}}/i18n.js`)).default;
        for (const lang of ["en", "es"]) Object.assign(out[lang], own[lang]);
      }}
      process.stdout.write(JSON.stringify(out));
    """)


@needs_node
def test_the_walk_reads_every_catalog():
    texts = catalogs()
    for lang in LANGS:
        keys = texts[lang]
        assert len(keys) > 3000 and sum(key.startswith("help.") for key in keys) > 300
        assert {"thread.title", "ext.offices.title", "ext.floor_plan.coordinator", "help.chat.office", "help.offices.view"} <= set(keys)
        assert not [key for key, value in keys.items() if not flat(value)]


# --- criterion 1: the words ---------------------------------------------------------------------------------------------------

def _affected() -> set[str]:
    texts = catalogs()
    return {key for lang in LANGS for key, value in texts[lang].items() if says(value)}


@needs_node
def test_no_text_of_simple_mode_says_thread_or_coordinator():
    texts = catalogs()
    problems = []
    for key in sorted(_affected() - set(ADVANCED_ONLY)):
        said = next(text for lang in LANGS for text in flat(texts[lang].get(key, "")) if WORDS.search(text))
        if key.endswith("_simple"):
            problems.append(f"{key}: the text of simple mode says it: {said}")
        elif not all(texts[lang].get(key + "_simple") for lang in LANGS):
            problems.append(f"{key}: no {key}_simple in both languages: {said}")
    assert not problems, "\n".join(problems)


def test_the_texts_left_alone_are_only_of_views_of_the_advanced_mode():
    for key, (path, guard) in ADVANCED_ONLY.items():
        assert guard in path.read_text(encoding="utf-8"), key


# A twin nobody chooses would leave the word on the screen. `modeKey("x")` chooses it, or a condition on the mode with another text.
CHOOSES = re.compile(r'(?:modeKey\(|(?:\bsimple|currentMode\(\) === "simple")\)? \? [^?]*: [^?:]*)$')


def _code_files() -> list[Path]:
    skip = lambda path: "vendor" in path.parts or "i18n" in path.parts or path.name in ("i18n.js", "help.js") or path.name.startswith("help-text")
    return [path for path in sorted(STATIC_DIR.rglob("*.js")) if not skip(path.relative_to(STATIC_DIR))]


@needs_node
def test_whoever_draws_one_of_those_texts_chooses_the_one_of_the_mode():
    keys = {key for key in _affected() - set(ADVANCED_ONLY) if not key.startswith("help.")} | {"new_session.effort_help"}
    uses, wrong = {key: 0 for key in keys}, []
    for path in _code_files():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for match in re.finditer(r'"([\w.]+)"', line):
                before = line[:match.start()]
                if match[1] not in keys or before.endswith(("helpFor(", "topic=")):      # a help topic may have the name of a text
                    continue
                uses[match[1]] += 1
                if not CHOOSES.search(before):
                    wrong.append(f"{path.relative_to(STATIC_DIR).as_posix()}:{number}: {match[1]}")
    assert not wrong, "\n".join(wrong)
    assert not [key for key, count in uses.items() if not count]


# A text written in the code, outside the catalogs: a string with a space or a capital, or what stands between two tags.
READ = re.compile(r'"([^"\n]*)"|\'([^\'\n]*)\'|>([^<>{}$`"]+)<')
AS_A_WORD = re.compile(r"(?<![\w.\-/#])(?:" + WORDS.pattern.split("(?:", 1)[1].rsplit(")(?!", 1)[0] + r")(?![\w\-/(]|\.\w)", re.IGNORECASE)


def test_no_text_written_in_the_code_says_them():
    found = []
    for path in [*_code_files(), *sorted(STATIC_DIR.glob("*.html"))]:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = re.sub(r"(^|\s)//.*$", "", line)
            for match in READ.finditer(code):
                text = next(group for group in match.groups() if group is not None).strip()
                if AS_A_WORD.search(text) and (" " in text or text[:1].isupper()):
                    found.append(f"{path.relative_to(STATIC_DIR).as_posix()}:{number}: {text}")
    assert not found, "\n".join(found)


# --- the help -------------------------------------------------------------------------------------------------------------------

DRAW_HELP = DOM_PRELUDE + f"""
  const {{ setCurrentMode }} = await import({uri("js", "gui-mode.js")});
  const {{ setLanguage }} = await import({uri("js", "i18n.js")});
  const {{ render, html }} = await import({uri("vendor", "htm-preact-standalone.module.js")});
  const {{ Help }} = await import({uri("js", "help.js")});
  const {{ registerHelp }} = await import({uri("js", "extensions.js")});
  const {{ HELP }} = await import({uri("js", "help-text.js")});
  const {{ helpEntries, searchPalette }} = await import({uri("js", "command-palette-model.js")});
  const topics = Object.keys(HELP);
  for (const name of __EXTENSIONS__) {{
    await import(`{EXTENSIONS.as_uri()}/${{name}}/i18n.js`);
    const own = (await import(`{EXTENSIONS.as_uri()}/${{name}}/help.js`)).HELP;
    registerHelp(own, name);
    topics.push(...Object.keys(own));
  }}
  const read = (topic) => {{
    const root = document.createElement("div");
    render(html`<${{Help}} topic=${{topic}} />`, root);
    const nodes = allElements(root), hint = nodes.find((node) => hasClass(node, "hint-text"));
    const entry = hint && {{ id: hint.id, title: hint.getAttribute("data-hint-title"), hint: hint.textContent,
      more: nodes.find((node) => hasClass(node, "help-more")).textContent, button: nodes.find((node) => hasClass(node, "help-toggle")).getAttribute("aria-label") }};
    render(null, root);
    return entry;
  }};
""".replace("__EXTENSIONS__", json.dumps([folder.name for folder in sorted(EXTENSIONS.iterdir()) if (folder / "help.js").is_file()]))


@lru_cache(maxsize=1)
def drawn_help() -> dict:
    """{mode: {lang: {topic: what <Help> draws}}} of every topic a view may name."""
    return run_node(DRAW_HELP + """
      const out = {};
      for (const mode of ["simple", "advanced"]) for (const lang of ["en", "es"]) {
        setCurrentMode(mode); setLanguage(lang);
        (out[mode] ||= {})[lang] = Object.fromEntries(topics.filter((topic) => !topic.endsWith("_simple")).map((topic) => [topic, read(topic)]));
      }
      process.stdout.write(JSON.stringify(out));
    """)


@needs_node
def test_no_help_of_simple_mode_says_them():
    drawn = drawn_help()["simple"]
    assert len(drawn["en"]) > 300 and set(ADVANCED["help"]["en"]) <= set(drawn["en"]) == set(drawn["es"])
    assert not [f"{lang} {topic}: {entry}" for lang in LANGS for topic, entry in drawn[lang].items() if not entry or says([entry[part] for part in ("title", "hint", "more", "button")])]


@needs_node
def test_the_help_of_advanced_mode_is_the_one_of_always():
    drawn = drawn_help()
    for lang in LANGS:
        for topic, entry in ADVANCED["help"][lang].items():
            seen = drawn["advanced"][lang][topic]
            assert (seen["title"], seen["hint"], seen["more"]) == (entry["title"], entry["hint"], " ".join(entry["more"])), topic
            plain = drawn["simple"][lang][topic]
            # The control goes on pointing at the same hint, and the help says as much as before: one sentence for each.
            assert plain["id"] == seen["id"] and plain["button"].count(plain["title"]) == 1
            twin = catalogs()[lang]["help." + topic + "_simple"]
            assert set(twin) == {"title", "hint", "more"} and len(twin["more"]) == len(entry["more"]), topic


@needs_node
def test_ctrl_k_lists_the_help_of_the_mode_and_each_topic_once():
    out = run_node(DRAW_HELP + """
      const out = {};
      for (const mode of ["simple", "advanced"]) for (const lang of ["en", "es"]) {
        setCurrentMode(mode); setLanguage(lang);
        const entries = helpEntries(HELP);
        (out[mode] ||= {})[lang] = { entries: entries.map((entry) => [entry.key, entry.label, entry.hint, entry.help]),
          found: searchPalette(entries, lang === "en" ? "refresh conversation" : "actualizar conversación").map((entry) => entry.key) };
      }
      process.stdout.write(JSON.stringify(out));
    """)
    names = [entry[0] for entry in out["simple"]["en"]["entries"]]
    assert len(names) == len(set(names)) > 250 and not [name for name in names if name.endswith("_simple")]
    for lang in LANGS:
        simple, advanced = out["simple"][lang], out["advanced"][lang]
        assert [entry[0] for entry in simple["entries"]] == [entry[0] for entry in advanced["entries"]] == names
        assert not [entry for entry in simple["entries"] if any(says(part) for part in entry[1:])]
        assert "help:thread.refresh" in simple["found"]
        seen = {entry[0][5:]: entry[1:] for entry in advanced["entries"]}
        for topic, entry in ADVANCED["help"][lang].items():
            if topic in seen:                                              # the help of an extension is not in Ctrl+K
                assert seen[topic] == [entry["title"], entry["hint"], entry], topic


# --- criterion 4: the advanced mode ---------------------------------------------------------------------------------------------

def test_the_texts_of_advanced_mode_did_not_change():
    texts = catalogs()
    changed = [f"{lang} {key}: {texts[lang].get(key)!r}" for lang in LANGS for key, text in ADVANCED["texts"][lang].items() if texts[lang].get(key) != text]
    assert not changed, "\n".join(changed)


# --- criterion 2: what the app is and what the model is ---------------------------------------------------------------------------

PLACES = DOM_PRELUDE + f"""
  FakeNode.prototype.focus = function () {{ document.activeElement = this; }};
  FakeNode.prototype.contains = function (node) {{ for (let n = node; n; n = n.parentNode) if (n === this) return true; return false; }};
  FakeNode.prototype.querySelector = () => null;
  document.addEventListener = () => {{}};
  document.removeEventListener = () => {{}};
  const {{ setCurrentMode }} = await import({uri("js", "gui-mode.js")});
  const {{ setLanguage }} = await import({uri("js", "i18n.js")});
  const {{ render, html }} = await import({uri("vendor", "htm-preact-standalone.module.js")});
  const {{ EffortControl }} = await import({uri("js", "effort-control.js")});
  const {{ ModelPicker }} = await import({uri("js", "model-picker.js")});
  const {{ WhoMenu }} = await import({uri("js", "office-chat.js")});
  const {{ MODEL_ROW }} = await import({uri("js", "office-chat-model.js")});
  const nothing = () => {{}};
  const texts = (root, name) => allElements(root).filter((node) => hasClass(node, name)).map((node) => node.textContent);
  const draw = async (view) => {{
    const root = document.createElement("div");
    render(view, root);
    const trigger = allElements(root).find((node) => hasClass(node, "ns-auto-trigger"));
    if (trigger) {{ trigger.emit("click", {{ target: trigger, currentTarget: trigger }}); await new Promise((resolve) => setTimeout(resolve, 30)); }}
    const seen = {{ help: texts(root, "ns-effort-help"), row: texts(root, "ns-auto-switch-row") }};
    render(null, root);
    return seen;
  }};
  const connections = {{ connections: [{{ id: "ollama", enabled: true, available: true }}, {{ id: "codex_cli", enabled: true, available: true }}] }};
  const read = async () => ({{
    effort: await draw(html`<${{EffortControl}} id="e" efforts=${{[{{ value: "low", checked: true }}, {{ value: "high" }}]}} onChoose=${{nothing}} />`),
    picker: await draw(html`<${{ModelPicker}} connections=${{connections}} selectedId=${{null}} onSelect=${{nothing}} loading=${{false}} error=${{null}}
      onRetry=${{nothing}} onConnect=${{nothing}} onAutoChange=${{nothing}} onEffortChange=${{nothing}} onSelectExecutor=${{nothing}} />`),
    office: await draw(html`<${{WhoMenu}} rows=${{[{{ id: MODEL_ROW, label: "Model", usable: true, ready: true }}]}} who=${{{{ id: MODEL_ROW }}}} officeId="bakery"
      auto=${{{{ on: true, effort: "medium", onAuto: nothing, onEffort: nothing }}}} onChoose=${{nothing}} onModel=${{nothing}} onEffort=${{nothing}}
      onRetry=${{nothing}} onLeave=${{nothing}} />`),
  }});
"""


@needs_node
def test_the_help_of_the_effort_says_what_the_app_and_the_model_are():
    out = run_node(PLACES + """
      const out = {};
      for (const mode of ["simple", "advanced"]) for (const lang of ["en", "es"]) { setCurrentMode(mode); setLanguage(lang); (out[mode] ||= {})[lang] = await read(); }
      process.stdout.write(JSON.stringify(out));
    """)
    for lang in LANGS:
        for place in ("effort", "picker", "office"):
            line, = out["simple"][lang][place]["help"]
            assert line.startswith(WHAT_IS_WHAT[lang]), place
            # What more effort costs stays, after the sentence, and names the limit. It is short: with one line more, the last level is out of
            # the menu at 1280 x 800. That it is slower is in the help behind the «?».
            assert line[len(WHAT_IS_WHAT[lang]):] == (" More effort uses more of your limit." if lang == "en" else " Más esfuerzo gasta más de tu límite.")
            assert out["advanced"][lang][place]["help"] == [ADVANCED["texts"][lang]["new_session.effort_help"]]
        for place in ("picker", "office"):
            assert ADVANCED["texts"][lang]["model_picker.auto_description"] in out["advanced"][lang][place]["row"][0]
            assert out["simple"][lang][place]["row"] and not says(out["simple"][lang][place]["row"])


# --- criterion 3: the office has one name -----------------------------------------------------------------------------------------

NAMES = f"""
  const {{ setCurrentMode }} = await import({uri("js", "gui-mode.js")});
  const {{ setLanguage, t }} = await import({uri("js", "i18n.js")});
  await import({uri("extensions", "offices", "i18n.js")});
  await import({uri("extensions", "floor_plan", "i18n.js")});
  const chat = await import({uri("js", "office-chat-model.js")});
  const box = await import({uri("js", "new-session-model.js")});
  const offices = await import({uri("extensions", "offices", "model.js")});
  const plan = await import({uri("extensions", "floor_plan", "model.js")});
  const start = await import({uri("js", "start-model.js")});
  const texts = await import({uri("js", "subagents-text.js")});
  const scene = {{ schema: plan.SCENE_SCHEMA, office: {{ id: "bakery", name: "Bakery" }}, areas: [{{ id: "menu", name: "Menu", members: [], state: "review" }}],
    orchestrator: {{ enabled: true, name: "Front desk", state: "review" }}, relations: [] }};
  const read = () => ({{
    chat: chat.officeMessages([{{ role: "assistant", text: "Hi" }}])[0].appName,
    row: offices.officeRows(scene, null, "simple")[0].name, title: offices.officeRows(scene, null, "simple")[0].title,
    waits: offices.officeStatus({{ id: "bakery", state: "ready" }}, scene, null).steps.map((step) => step.text),
    list: plan.describeScene(scene)[0], selected: plan.selectedLine({{ kind: "coordinator", state: "Idle" }}),
    folders: [{{ mode: "orchestrator", office_id: "bakery" }}, {{ mode: "orchestrator" }}, {{ mode: "single" }}, {{ mode: "single-executor" }}, {{}}, {{ mode: "orchestrator", office_id: "gone" }},
      {{ mode: "orchestrator", office_id: "bakery", area_id: "menu" }}]
      .map((folder) => box.folderContextText(folder, [{{ id: "bakery", name: "Bakery" }}], simple)),
    note: start.TRY_MOCK_NOTE, child: texts.childTitle({{ kind: "thread", id: "codex:4444" }}),
    kept: scene.orchestrator.name,
  }});
  let simple = true;
"""


@needs_node
def test_the_office_has_one_name_in_the_chat_in_offices_and_in_the_floor_plan():
    out = run_node(NAMES + """
      const out = {};
      for (const mode of ["simple", "advanced"]) for (const lang of ["en", "es"]) { setCurrentMode(mode); setLanguage(lang); simple = mode === "simple"; (out[mode] ||= {})[lang] = read(); }
      // The note is a constant of its module: it follows the mode as it follows the language.
      setCurrentMode("simple"); out.back = start.TRY_MOCK_NOTE;
      process.stdout.write(JSON.stringify(out));
    """)
    for lang in LANGS:
        simple, advanced, old = out["simple"][lang], out["advanced"][lang], ADVANCED["texts"][lang]
        assert {simple["chat"], simple["row"], simple["title"], catalogs()[lang]["thread.office.coordinator"],
                catalogs()[lang]["ext.offices.create.coordinator_simple"], catalogs()[lang]["ext.floor_plan.coordinator_simple"]} == {OFFICE[lang]}
        assert simple["list"].startswith(OFFICE[lang] + ": ") and simple["selected"] == OFFICE[lang] + ": Idle"
        assert simple["waits"][-1].endswith("Menu and the office" if lang == "en" else "Menu y la oficina"), simple["waits"]
        assert simple["note"] == catalogs()[lang]["start.try_mock_note_simple"]
        assert simple["child"] == ("Conversation 4444" if lang == "en" else "Conversación 4444")
        # The name the office gave to its own coordination is data: nobody writes over it.
        assert simple["kept"] == advanced["kept"] == "Front desk"
        assert (advanced["chat"], advanced["row"], advanced["title"]) == (old["new_session.office_chat_coordinator"], *[old["ext.offices.coordination"]] * 2)
        assert advanced["selected"] == old["ext.floor_plan.selected_coordinator"].replace("{state}", "Idle")
        assert advanced["waits"][-1].endswith("Menu " + ("and " if lang == "en" else "y ") + old["ext.offices.coordination"])
        assert advanced["note"] == old["start.try_mock_note"] and advanced["child"] == old["subagents.thread"] + " 4444"
        assert not says(list(simple.values()))
    assert out["back"] == out["simple"]["es"]["note"]


@needs_node
def test_a_recent_folder_says_who_goes_on_with_it():
    out = run_node(NAMES + """
      const out = {};
      for (const mode of ["simple", "advanced"]) for (const lang of ["en", "es"]) { setCurrentMode(mode); setLanguage(lang); simple = mode === "simple"; (out[mode] ||= {})[lang] = read().folders; }
      process.stdout.write(JSON.stringify(out));
    """)
    for lang in LANGS:
        texts = catalogs()[lang]
        # Without an office the page goes on as the chat with an app, which is what simple mode offers there.
        assert out["simple"][lang] == ["Bakery · " + WHOLE_OFFICE[lang], texts["new_session.single_executor_session"],
                                       texts["new_session.single_session"], texts["new_session.single_executor_session"], "", "",
                                       "Bakery"]                         # one area of it, not the whole office
        assert out["advanced"][lang] == ["Bakery · " + ADVANCED["texts"][lang]["new_session.coordinator_mode"], ADVANCED["texts"][lang]["new_session.coordinator_mode"],
                                         texts["new_session.single_session"], texts["new_session.single_executor_session"], "",
                                         "gone · " + ADVANCED["texts"][lang]["new_session.coordinator_mode"],
                                         "Bakery · " + ADVANCED["texts"][lang]["new_session.coordinator_mode"]]
        assert texts["new_session.office_coordinator"] == "{office} · " + WHOLE_OFFICE[lang]
