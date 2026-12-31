# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T18: an office is created by talking: each answer says what changed, a live card shows the coordinator and the areas, and
the installation card of a package without code is one sentence and one row of buttons.

The rules and the page run in Node; one test reads the card of a real package; one measures the page in Edge at 1280 and 375 px.
Nothing here starts a real app or calls a real model."""
from __future__ import annotations

import functools
import http.server
import io
import json
import os
import re
import subprocess
import threading
import zipfile
from pathlib import Path

import pytest
import yaml

from edge_gate import EDGE, STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.gui import STATIC_DIR
from multiagent.services.office_draft import OfficeDraftServices
from multiagent.services.offices import OFFICE_NOTICE
from tests.test_ofa_t09 import GOOD, world  # noqa: F401  (world is a fixture)
from tests.test_ofa_t10 import STAGED
from tests.test_ofa_t11 import EDGE_PAGE, EDGE_RUN, EXT, MODEL, NODE, PAGE, needs_node, run_node
from tests.test_ofa_t13 import CLAUDE, CLICK, CODEX, OLLAMA_OFF


def area(name, **more):
    return {"name": name, "purpose": f"Writes about {name}", "asks": f"What {name}?", "delivers": f"A text of {name}", "rules": ["No prices."],
            "sensitive": False, **more}


OFFICE = {"name": "Bakery", "description": "Prepares the week.", "areas": [area("Menu"), area("Shop"), area("News", sensitive=True)]}
NO_CHANGES = {"added": [], "removed": [], "modified": []}
# The card of a package without code, as the server gives it for a draft.
PLAIN = {
    "stage_id": "s1", "approval_id": "ap1", "fingerprint": "f1", "kind": "install", "level": "data", "notice": OFFICE_NOTICE,
    "office": {"id": "bakery", "name": "Bakery"}, "risk_ack_required": False, "file_tools_configured": False,
    "import_checks": {"rehearsal_required": False}, "file_changes": [],
    "scan": {"state": "not_installed", "areas": {"menu": {"state": "not_installed"}}},
    "code": {"present": False, "files": [], "functions": [], "functions_unverified": False, "python_contracts": [],
             "python_contracts_unverified": False},
    "areas": [{"id": name.lower(), "name": name, "sensitivity": level, "members": [], "requires": {"covered": True, "text": "x"}, "declares": {},
               "workflow_declarations": []} for name, level in (("Menu", "normal"), ("Shop", "normal"), ("News", "sensitive"), ("Web", "normal"))],
}


# --- the rules -----------------------------------------------------------------------------------------------------------

TALK = MODEL + r"""
  const talks = (language = "en") => { ui.setLanguage(language); return office.state.turns.map((turn) => m.turnView(turn)); };
  const reply = (change = {}, more = {}) => ({ reason: "", model: "small", tier: "local", draft: { ...draft, ...change }, coordinator: "Coordination", limits: [], notes: [], ...more });
  const first = async () => { office.setText("I sell bread"); office.ask(send); sent.at(-1).resolve(reply()); await tick(); };
  const correct = async (words, answer) => { office.setCorrection(words); office.ask(send, { correct: true }); answer instanceof Error ? sent.at(-1).reject({ status: 500, code: "http_500" }) : sent.at(-1).resolve(answer); await tick(); };
"""


def talk(body: str, draft=OFFICE, **values):
    return run_node(TALK + body, DRAFT=draft, **values)


@needs_node
def test_each_answer_says_what_changed_and_nothing_changed_is_said_too():
    out = talk(r"""
      await first();
      const none = { added: [], removed: [], modified: [] };
      await correct("Add a web area", reply({ areas: [...draft.areas, { ...draft.areas[0], name: "Web" }] }, { changes: { ...none, added: ["Web"] } }));
      await correct("Change two", reply({}, { changes: { added: [], removed: ["Web"], modified: [{ area: "Menu", fields: ["purpose", "rules"] }, { area: "Shop", fields: ["sensitive"] }] } }));
      await correct("Nothing", reply({}, { changes: none }));
      await correct("Another name", reply({ name: "Bakery 2", description: "Other." }, { changes: none }));
      await correct("Another order", reply({ name: "Bakery 2", description: "Other.", areas: [draft.areas[1], draft.areas[0], draft.areas[2]] }, { changes: none }));
      await correct("An older server", reply());
      console.log(JSON.stringify({ en: talks("en"), es: talks("es") }));
    """)
    for language in ("en", "es"):
        assert [turn["kind"] for turn in out[language]] == ["person", "answer"] * 7
    said = [turn["text"] for turn in out["en"] if turn["kind"] == "person"]
    assert said == ["I sell bread", "Add a web area", "Change two", "Nothing", "Another name", "Another order", "An older server"]
    en, es = ([" ".join(line["text"] for line in turn["lines"]) for turn in out[language] if turn["kind"] == "answer"] for language in ("en", "es"))
    assert en[0] == "Prepared a draft with 3 areas." and es[0] == "Preparó un borrador con 3 áreas."
    assert en[1] == "Added: Web." and es[1] == "Agregó: Web."
    assert "Removed: Web." in en[2] and "Changed “Menu”: what it does and rules." in en[2] and "Changed “Shop”: private data." in en[2]
    assert "Quitó: Web." in es[2] and "Cambió «Menu»: qué hace y reglas." in es[2]
    assert en[3] == "Nothing changed." and es[3] == "No cambió nada."
    # the server compares the areas; a new name, description or order is a change too and is never told as «nothing»
    assert "“Bakery 2”" in en[4] and "description" in en[4] and "Nothing" not in en[4]
    assert en[5] == "The areas are listed in another order." and es[5] == "Las áreas salen en otro orden en la lista."
    assert en[6] and "Nothing" not in en[6]                              # without the comparison nobody says that nothing changed


@needs_node
def test_a_failed_correction_keeps_the_draft_the_words_and_the_conversation():
    out = talk(r"""
      await first();
      const before = JSON.stringify([office.state.answer, office.state.turns]);
      await correct("Add a web area", new Error("down"));
      const failed = [JSON.stringify([office.state.answer, office.state.turns]) === before, office.state.correction];
      await correct("Add a web area", { reason: "timeout", draft: null });
      const noDraft = [JSON.stringify([office.state.answer, office.state.turns]) === before, office.state.correction, Boolean(office.state.notice)];
      office.ask(send, { correct: true }); office.stopWaiting(); sent.at(-1).resolve(reply({ name: "Late" })); await tick();
      console.log(JSON.stringify({ failed, noDraft, late: JSON.stringify([office.state.answer, office.state.turns]) === before }));
    """)
    assert out == {"failed": [True, "Add a web area"], "noDraft": [True, "Add a web area", True], "late": True}


@needs_node
def test_what_was_not_done_and_the_warnings_come_from_the_answer():
    out = talk(r"""
      const app = { tier: "app", executor_id: "codex_cli" };
      const read = (more, language) => { ui.setLanguage(language); return m.turnView({ kind: "answer", reply: reply({}, more), before: null }); };
      const more = { ...app, notes: ["<b>Did not search</b>", 7], limits: ["Menu", "Shop"] };
      console.log(JSON.stringify({ en: read(more, "en"), es: read(more, "es"), clean: read(app, "en"), model: read({}, "en"),
        one: ["en", "es"].map((language) => read({ ...app, limits: ["Shop"] }, language).warning) }));
    """)
    assert out["en"]["author"] == out["es"]["author"] == "Codex"
    assert out["en"]["notesTitle"] == "What Codex says it did not do" and out["es"]["notesTitle"] == "Lo que Codex dice que no hizo"
    assert out["en"]["notes"] == ["<b>Did not search</b>"]
    # the server warns about what an area promises, never about what the person asks it for
    assert out["one"] == ["Check Shop: from its description, it seems to do more than write. An area only gives you a text; it does not program, publish or browse.",
                          "Revisa Shop: por su descripción, parece que hará algo más que escribir. Un área solo te entrega un texto; no programa, no publica ni navega."]
    assert out["en"]["warning"].startswith("Check Menu and Shop: from their descriptions, they seem to do more than write.")
    assert out["es"]["warning"].startswith("Revisa Menu y Shop: por su descripción, parece que harán algo más que escribir.")
    assert out["clean"]["notes"] == [] and out["clean"]["warning"] == "" and out["model"]["author"] != "Codex"


@needs_node
def test_new_and_changed_areas_are_marked_with_words():
    out = talk(r"""
      const twice = [...draft.areas, { ...draft.areas[0] }];
      const read = (answer, language = "en") => { ui.setLanguage(language); return m.draftView(answer).areas.map((item) => item.mark); };
      const changes = { added: ["Menu"], removed: [], modified: [{ area: "Shop", fields: ["asks", "delivers"] }] };
      console.log(JSON.stringify({ first: read(reply()), en: read(reply({ areas: twice }, { changes })), es: read(reply({ areas: twice }, { changes }), "es"),
        names: [ui.setLanguage("en"), m.draftView(reply()).areaNames].at(-1) }));
    """)
    assert out["first"] == ["", "", ""]
    assert out["en"] == ["", "Changed: what you ask it for and what it gives you", "", "New"]      # of two equal names, the last one is the new one
    assert out["es"] == ["", "Cambió: qué se le pide y qué entrega", "", "Nueva"] and out["names"] == "Menu, Shop, and News"


@needs_node
def test_editing_an_area_by_hand_checks_it_and_goes_with_the_next_correction():
    out = talk(r"""
      await first();
      await correct("Change the menu", reply({}, { changes: { added: [], removed: [], modified: [{ area: "Menu", fields: ["rules"] }] } }));
      office.setCorrection("Shorter");
      office.startEdit(0);
      const open = { values: office.state.editing.values, main: m.mainAction(office.state), ready: office.ready(true) };
      const total = sent.length;
      office.ask(send, { correct: true }); office.stage(send, "en"); office.showOther();
      const held = [sent.length - total, office.state.answer.draft.name];
      const wrong = [];
      for (const [field, value] of [["name", "  "], ["purpose", "x".repeat(601)], ["rules", "a\nb\nc\nd\ne\nf\ng"], ["rules", "y".repeat(401)]]) {
        const good = office.state.editing.values[field];
        office.setEdit(field, value); office.saveEdit(); wrong.push([m.editError(office.state.editing.values), office.state.answer.draft.areas[0].name]); office.setEdit(field, good);
      }
      office.setEdit("name", " Card "); office.setEdit("rules", "Be short.\n\n  No prices.  "); office.saveEdit();
      const saved = { area: office.state.answer.draft.areas[0], editing: office.state.editing, mark: m.draftView(office.state.answer).areas.map((item) => item.mark), other: Boolean(office.state.other), last: m.turnView(office.state.turns.at(-1)) };
      office.startEdit(1); office.setEdit("name", "Never"); office.cancelEdit();
      const cancelled = office.state.answer.draft.areas[1].name, turns = office.state.turns.length;
      office.startEdit(1); office.saveEdit();                       // nothing written: nothing to tell
      office.ask(send, { correct: true });
      console.log(JSON.stringify({ open, held, wrong, saved, cancelled, same: office.state.turns.length === turns, body: sent.at(-1).body }));
    """)
    assert out["open"] == {"values": {"name": "Menu", "purpose": "Writes about Menu", "asks": "What Menu?", "delivers": "A text of Menu", "rules": "No prices."},
                           "main": "edit", "ready": False}
    assert out["held"] == [0, "Bakery"]
    assert all(text and name == "Menu" for text, name in out["wrong"]) and len({text for text, _ in out["wrong"]}) == 4
    assert out["saved"]["area"] == {**OFFICE["areas"][0], "name": "Card", "rules": ["Be short.", "No prices."]}
    assert out["saved"]["editing"] is None and out["saved"]["mark"] == ["Edited by you", "", ""] and out["saved"]["other"] is True
    assert out["saved"]["last"]["kind"] == "note" and "Card" in out["saved"]["last"]["text"]
    assert out["cancelled"] == "Shop" and out["same"] is True
    assert [item["name"] for item in out["body"]["previous"]["areas"]] == ["Card", "Shop", "News"] and out["body"]["correction"] == "Shorter"


@needs_node
def test_going_back_is_told_in_the_conversation_and_undone_with_it():
    out = talk(r"""
      await first();
      await correct("Other", reply({ name: "Two" }, { changes: { added: [], removed: [], modified: [] } }));
      const before = office.state.turns.length; office.showOther(); const back = talks("es").at(-1), more = office.state.turns.length - before;
      office.showOther(); const forth = office.state.turns.length - before;
      office.showOther(); await correct("From the first", reply({ name: "Three" }));
      console.log(JSON.stringify({ back, more, forth, kinds: talks().map((turn) => turn.kind), after: [office.finish(), office.state.turns] }));
    """)
    assert out["back"] == {"kind": "note", "text": "Volviste al borrador anterior."} and out["more"] == 1 and out["forth"] == 0
    assert out["kinds"] == ["person", "answer", "person", "answer", "note", "person", "answer"]
    assert out["after"] == ["Three", []]


# --- the package decides whether it carries programs ----------------------------------------------------------------------

def text_only(*cards):
    return run_node("const m = await import(__IMPORT_MODEL__); console.log(JSON.stringify(__CARDS__.map((card) => m.cardView(card).textOnly)));"
                    .replace("__IMPORT_MODEL__", json.dumps((EXT / "import-model.js").as_uri())), CARDS=list(cards))


@needs_node
def test_only_a_package_whose_own_data_has_no_code_is_called_text_only():
    code = PLAIN["code"]
    risky = [
        {**PLAIN, "level": "code"}, {**PLAIN, "code": {**code, "present": True}}, {**PLAIN, "code": {**code, "files": ["functions.py"]}},
        {**PLAIN, "code": {**code, "functions": ["a.b"]}}, {**PLAIN, "code": {**code, "functions_unverified": True}},
        {**PLAIN, "code": {**code, "python_contracts": ["Out"]}}, {**PLAIN, "code": {**code, "python_contracts_unverified": True}},
        {**PLAIN, "risk_ack_required": True}, {**PLAIN, "scan": {"state": "pending", "approval_id": "x"}}, {**PLAIN, "scan": {"state": "running"}},
        {**PLAIN, "scan": {"state": "caution", "areas": {}}}, {**PLAIN, "scan": {"state": "off", "areas": {"menu": {"state": "caution"}}}},
        {key: value for key, value in PLAIN.items() if key != "code"}, {key: value for key, value in PLAIN.items() if key != "level"}, STAGED, {},
    ]
    assert text_only(PLAIN, {**PLAIN, "scan": {"state": "off", "areas": {}}}, *risky) == [True, True, *[False] * len(risky)]


@needs_node
def test_the_real_card_of_a_draft_is_text_only(world):  # noqa: F811
    card = OfficeDraftServices(world()).stage(GOOD, screen_language="es")
    assert text_only(json.loads(json.dumps(card))) == [True]


@needs_node
def test_an_imported_package_without_privacy_levels_says_which_areas_need_one(world):  # noqa: F811
    made = world()
    package = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(OfficeDraftServices(made).package_bytes(GOOD))) as old, zipfile.ZipFile(package, "w") as new:
        for name in old.namelist():
            office = yaml.safe_load(old.read(name)) if name == "office.yaml" else None
            if office:
                del office["areas"][0]["sensitivity"]
            new.writestr(name, yaml.safe_dump(office, allow_unicode=True) if office else old.read(name))
    card = json.loads(json.dumps(made.offices.stage_zip(package.getvalue(), filename="someone.zip")))
    out = run_node("""const m = await import(__IMPORT_MODEL__), ui = await import(__I18N__); await import(__TEXTS__);
      const read = (card, language) => { ui.setLanguage(language); const view = m.cardView(card); return [view.textOnly, m.plainCard(view)]; };
      const none = { ...__PLAIN__, areas: __PLAIN__.areas.map((area) => ({ ...area, sensitivity: "normal" })) };
      console.log(JSON.stringify({ en: read(__CARD__, "en"), es: read(__CARD__, "es"), normal: read(none, "en")[1] }));"""
                   .replace("__IMPORT_MODEL__", json.dumps((EXT / "import-model.js").as_uri())).replace("__I18N__", json.dumps((STATIC_DIR / "js" / "i18n.js").as_uri()))
                   .replace("__TEXTS__", json.dumps((EXT / "i18n.js").as_uri())),
                   CARD=card, PLAIN=PLAIN)
    name = GOOD["areas"][0]["name"]
    assert out["en"][0] is out["es"][0] is True
    assert out["en"][1]["noLevel"] == f"No privacy level: {name}. You will need to choose it in Privacy before using an app."
    assert out["es"][1]["noLevel"] == f"Sin nivel de privacidad: {name}. Tendrás que elegirlo en Privacidad antes de usar una app."
    assert out["normal"]["noLevel"] == out["normal"]["touches"] == ""


# --- the page ------------------------------------------------------------------------------------------------------------

NARROW = 'globalThis.window ??= globalThis; window.matchMedia = (query) => ({ matches: query.includes("max-width"), addEventListener() {}, removeEventListener() {} });'

HERE = CLICK + r"""
  const none = { added: [], removed: [], modified: [] };
  const reply = (change = {}, more = {}) => ({ reason: "", model: "small", tier: "app", executor_id: "claude_cli", draft: { ...cfg.draft, ...change }, coordinator: "Coordination", limits: [], notes: [], ...more });
  const answer = async (value) => { waiting.at(-1).answer(value); await settle(); };
  const drafted18 = async (value = reply()) => { await start(); await choose("Claude"); press(primary()[0]); await settle(); await answer(value); };
  const correct18 = async (words, value) => { write("offices-create-correction", words); await settle(); press(primary()[0]); await settle(); await answer(value); };
  const turns = () => find(root, "offices-create-turn");
  const inOrder = (from, ...classes) => { const all = allElements(from); return classes.map((cls) => all.findIndex((n) => hasClass(n, cls))); };
"""


def page(body, language="en", options=(OLLAMA_OFF, CLAUDE, CODEX), draft=OFFICE, card=PLAIN, before="", **config):
    return run_node(PAGE.replace("  const root = document", before + "\n  const root = document", 1) + HERE + body + "\n  render(null, root);",
                    CFG={"language": language, "mode": "simple", "offices": [], "draft": draft, "card": card, "options": list(options), **config})


@needs_node
@pytest.mark.parametrize("language,words", [
    ("es", ["La oficina", "Recibe tu pedido", "Áreas", "Menu, Shop y News", "No cambió nada.", "Lo que Claude dice que no hizo", "Nueva", "Preparó un borrador"]),
    ("en", ["The office", "Takes your request", "Areas", "Menu, Shop, and News", "Nothing changed.", "What Claude says it did not do", "New", "Prepared a draft"])])
def test_the_conversation_is_first_and_the_live_card_has_the_coordinator_on_top(language, words):
    out = page(r"""
      await drafted18(reply({}, { notes: ["<img src=x onerror=alert(1)>"], limits: ["Menu"] }));
      const card = () => find(root, "offices-create-draft")[0];
      const one = { turns: turns().map(read), order: inOrder(root, "offices-create-talk", "offices-create-draft"), inside: inOrder(card(), "offices-create-coordinator", "offices-create-areas"),
        coordinator: read(find(card(), "offices-create-coordinator")[0]), marks: find(card(), "offices-create-mark").length, images: allElements(root).filter((n) => n.localName === "img").length,
        tabs: allElements(root).filter((n) => n.getAttribute("role") === "tab").length };
      await correct18("Add a web area", reply({ areas: [...cfg.draft.areas, { ...cfg.draft.areas[0], name: "Web" }] }, { changes: { ...none, added: ["Web"] } }));
      const two = { last: read(turns().at(-1)), focus: document.activeElement === turns().at(-1), marks: find(card(), "offices-create-area").map((n) => find(n, "offices-create-mark").map(read)) };
      await correct18("Is it fine?", reply({}, { changes: none, executor_id: "claude_cli" }));
      console.log(JSON.stringify({ one, two, nothing: read(turns().at(-1)), lone: primary() }));
    """, language)
    one = out["one"]
    assert one["turns"][0].endswith("I sell cakes") and words[7] in one["turns"][1]
    assert -1 < one["order"][0] < one["order"][1] and -1 < one["inside"][0] < one["inside"][1] and one["tabs"] == 0
    # the coordinator is named in the language of the page, whatever the server guessed for the package
    assert one["coordinator"].startswith(words[0]) and all(text in one["coordinator"] for text in words[1:4])
    assert words[5] in one["turns"][1] and "<img src=x onerror=alert(1)>" in one["turns"][1] and one["images"] == one["marks"] == 0
    assert out["two"]["focus"] is True and "Web" in out["two"]["last"] and out["two"]["marks"] == [[], [], [], [words[6]]]
    assert words[4] in out["nothing"] and len(out["lone"]) == 1


@needs_node
def test_who_prepares_it_can_change_between_two_messages():
    out = page(r"""
      await drafted18();
      write("offices-create-correction", "Shorter"); await settle(); await choose("Codex");
      const main = primary()[0]; press(main); await settle(); const body = waiting.at(-1).body;
      await answer(reply({}, { executor_id: "codex_cli", changes: none }));
      console.log(JSON.stringify({ main, app: body.executor_id, previous: body.previous.name, turns: turns().map(read) }));
    """)
    assert "Codex" in out["main"] and out["app"] == "codex_cli" and out["previous"] == "Bakery"
    assert "Claude" in out["turns"][1] and "Codex" in out["turns"][3]


@needs_node
def test_the_fields_of_an_area_are_behind_edit():
    out = page(r"""
      await drafted18();
      const fields = () => allElements(find(root, "offices-create-draft")[0]).filter((n) => ["input", "textarea"].includes(n.localName));
      const folded = fields().length;
      const second = () => find(root, "offices-create-area")[1];
      const edit = () => allElements(second()).find((n) => n.localName === "button" && hasClass(n, "btn"));
      edit().focus(); edit().emit("click"); await settle();
      const open = { ids: fields().map((n) => n.id || n.getAttribute("id")), focus: document.activeElement === fields()[0], main: primary(), use: button(text("create.use")).disabled };
      write("offices-create-edit-purpose", "Sells the bread"); await settle();
      press(primary()[0]); await settle();
      console.log(JSON.stringify({ folded, open, text: read(second()), focus: document.activeElement === edit(), main: primary(), left: fields().length, calls: calls.length }));
    """)
    assert out["folded"] == out["left"] == 0 and len(out["open"]["ids"]) == 5 and out["open"]["focus"] is True
    assert out["open"]["main"] == ["Save changes"] and out["open"]["use"] is True
    assert "Sells the bread" in out["text"] and "Edited by you" in out["text"] and out["focus"] is True
    assert out["main"] == ["Use this draft"] and out["calls"] == 4                  # one request with its click: editing sends nothing


@needs_node
@pytest.mark.parametrize("language,office,talk_tab", [("en", "Office · 3", "Conversation"), ("es", "Oficina · 3", "Conversación")])
def test_on_a_narrow_screen_the_card_is_a_tab_with_its_number_of_areas(language, office, talk_tab):
    out = page(r"""
      const shown = () => ["offices-create-talk", "offices-create-draft"].map((cls) => !find(root, cls)[0].hidden);
      const tabs = () => allElements(root).filter((n) => n.getAttribute("role") === "tab");
      const picked = () => read(tabs().find((n) => n.getAttribute("aria-selected") === "true"));
      await drafted18();
      const first = { tabs: tabs().map(read), picked: picked(), shown: shown(), focus: document.activeElement.localName };
      tabs()[0].emit("click"); await settle(); const pressed = shown();
      await correct18("Add a web area", reply({ areas: [...cfg.draft.areas, { ...cfg.draft.areas[0], name: "Web" }] }, { changes: { ...none, added: ["Web"] } }));
      const second = { tabs: tabs().map(read), shown: shown(), focus: document.activeElement === turns().at(-1) };
      const swap = button(text("create.previous")); tabs()[1].emit("click"); await settle();
      press(text("create.previous")); await settle();
      console.log(JSON.stringify({ first, pressed, second, back: [shown(), read(document.activeElement)] }));
    """, language, before=NARROW)
    assert out["first"] == {"tabs": [talk_tab, office], "picked": office, "shown": [False, True], "focus": "h4"}
    assert out["pressed"] == [True, False]
    assert out["second"] == {"tabs": [talk_tab, office.replace("3", "4")], "shown": [True, False], "focus": True}
    assert out["back"] == [[False, True], "Bakery"]


@needs_node
@pytest.mark.parametrize("advice", [{"notes": ["I did not search"]}, {"limits": ["Menu"]}])
def test_on_a_narrow_screen_a_first_draft_with_something_to_read_opens_the_conversation(advice):
    out = page(r"""
      const shown = () => ["offices-create-talk", "offices-create-draft"].map((cls) => !find(root, cls)[0].hidden);
      await drafted18(reply({}, cfg.advice));
      const first = [shown(), document.activeElement === turns().at(-1)];
      allElements(root).filter((n) => n.getAttribute("role") === "tab")[1].emit("click"); await settle(); const pressed = shown();
      render(null, root); await show(); const back = shown();                       // the person comes back: it is still what there is to read
      press(text("create.use")); await settle(); await answer(cfg.card);
      press(text("create.back")); await settle(); await settle();
      console.log(JSON.stringify({ first, pressed, back, after: [shown(), document.activeElement.localName] }));
    """, before=NARROW, advice=advice)
    assert out == {"first": [[True, False], True], "pressed": [False, True], "back": [True, False], "after": [[False, True], "h4"]}


# --- the installation ----------------------------------------------------------------------------------------------------

CARD_READ = r"""
  const row = () => find(root, "offices-import-row-main")[0];
  const buttons = () => allElements(row()).filter((n) => n.localName === "button" && hasClass(n, "btn")).map(read);
"""


@needs_node
@pytest.mark.parametrize("language,sentence,labels", [
    ("es", "4 áreas, y la oficina reparte tus pedidos. Solo contiene instrucciones, sin programas.", ["Instalar oficina", "Probar con datos de ejemplo", "Volver al borrador"]),
    ("en", "4 areas, and the office shares out your requests. It only has instructions, no programs.", ["Install office", "Try with example data", "Back to the draft"])])
def test_a_draft_installs_from_one_sentence_and_one_row(language, sentence, labels):
    out = page(CARD_READ + r"""
      await drafted18(); press(text("create.use")); await settle(); await answer(cfg.card);
      const shown = read(find(root, "offices-importer")[0]), labels = buttons(), main = primary();
      const tries = allElements(root).filter((n) => n.localName === "button" && read(n) === labels[1]).length;
      press(labels[1]); await settle();
      const trying = [waiting.at(-1).url, waiting.at(-1).body, button(labels[0]).disabled];
      await answer({ state: "finished", flows: [], deleted: true });
      const tried = find(root, "offices-ia-result").length;
      press(labels[2]); await settle();
      console.log(JSON.stringify({ shown, labels, main, tries, trying, tried, back: [calls.at(-1).url, read(document.activeElement)] }));
    """, language)
    assert sentence in out["shown"] and "Menu · Shop · News · Web" in out["shown"]
    assert out["labels"] == labels and out["main"] == labels[:1] and out["tries"] == 1
    assert "carpeta de trabajo" not in out["shown"] and "working directory" not in out["shown"]
    assert not re.search(r"\bmock\b|revisa el código|review the code|escáner|scanner", out["shown"], re.I), out["shown"]
    assert {"es": "se aprueban los equipos", "en": "approves the teams"}[language] in out["shown"]          # what the one approval covers stays
    assert {"es": "News (Sensible)", "en": "News (Sensitive)"}[language] in out["shown"]
    assert out["trying"] == ["/gui/api/offices/stage/s1/rehearse", {}, False] and out["tried"] == 1
    assert out["back"] == ["/gui/api/offices/stage/s1/discard", "Bakery"]


@needs_node
def test_a_package_with_code_keeps_every_warning_even_from_a_draft():
    out = page(CARD_READ + r"""
      await drafted18(); press(text("create.use")); await settle(); await answer(cfg.card);
      const tries = allElements(root).filter((n) => n.localName === "button" && read(n) === text("ia.rehearse")).length;
      console.log(JSON.stringify({ tries, shown: read(find(root, "offices-importer")[0]), row: find(root, "offices-import-row-main").length, blocked: button(text("install.button")).disabled }));
    """, card=STAGED)
    for warning in ("This office includes custom code.", "Review the code before installing", "the file was not run", "I accept the risks"):
        assert warning in out["shown"], warning
    assert "no programs" not in out["shown"] and out["tries"] == 1 and out["row"] == 0 and out["blocked"] is True


@needs_node
@pytest.mark.parametrize("language,label", [("en", "Open Bakery"), ("es", "Abrir Bakery")])
def test_installing_keeps_its_approval_and_ends_in_a_link_to_the_office(language, label):
    out = page(r"""
      const plainFetch = globalThis.fetch;
      globalThis.fetch = async (path, options = {}) => { const done = await plainFetch(path, options); return String(path).endsWith("/install") ? ok({ office: { id: "bakery 1", name: "Bakery" } }) : done; };
      await drafted18(); press(text("create.use")); await settle(); await answer(cfg.card);
      const before = calls.length; press(text("install.button")); await settle(); await settle();
      const link = allElements(root).find((n) => n.localName === "a" && read(n) === cfg.label);
      const done = { urls: calls.slice(before).map((c) => c.url), href: link && link.getAttribute("href"), notice: read(find(root, "offices-create-installed")[0]), importer: find(root, "offices-importer").length, main: primary() };
      press(text("privacy.close")); await settle();
      const closed = find(root, "offices-create-done").length;
      press(text("create.button")); await settle();
      console.log(JSON.stringify({ done, closed, fresh: box("offices-create-text").value }));
    """, language, label=label)
    assert out["done"]["urls"] == ["/gui/api/approvals/ap1/challenge", "/gui/api/approvals/ap1/decision", "/gui/api/offices/stage/s1/install"]
    assert out["done"]["href"] == "#new/office/bakery%201" and "Bakery" in out["done"]["notice"] and out["done"]["importer"] == 0
    assert out["done"]["main"] == [label] and out["closed"] == 0 and out["fresh"] == ""


@needs_node
def test_create_an_office_after_installing_starts_another_one_at_once():
    out = page(r"""
      const plainFetch = globalThis.fetch;
      globalThis.fetch = async (path, options = {}) => { const done = await plainFetch(path, options); return String(path).endsWith("/install") ? ok({ office: { id: "bakery", name: "Bakery" } }) : done; };
      await drafted18(); press(text("create.use")); await settle(); await answer(cfg.card); press(text("install.button")); await settle(); await settle();
      const entry = () => allElements(find(root, "offices-create-entry")[0]).find((n) => n.localName === "button");
      const before = [find(root, "offices-create-done").length, entry().getAttribute("aria-expanded")];
      entry().emit("click"); await settle();
      const again = { done: find(root, "offices-create-done").length, focus: document.activeElement === box("offices-create-text"), empty: box("offices-create-text").value,
        expanded: entry().getAttribute("aria-expanded"), notice: find(root, "offices-create-installed").length };
      entry().emit("click"); await settle();
      console.log(JSON.stringify({ before, again, closed: find(root, "offices-create").length, focus: document.activeElement === entry() }));
    """)
    assert out["before"] == [1, "false"]                                  # the button opens a new one: that is not on screen yet
    assert out["again"] == {"done": 0, "focus": True, "empty": "", "expanded": "true", "notice": 0}
    assert out["closed"] == 0 and out["focus"] is True


# --- texts and geometry --------------------------------------------------------------------------------------------------

def test_the_texts_have_both_languages_and_no_words_of_the_inside():
    source = (EXT / "i18n.js").read_text(encoding="utf-8")
    en, es = re.split(r"\nconst es = ", source, maxsplit=1)
    lines = lambda block: dict(re.findall(r'^  "(ext\.offices\.(?:create|import|ia)\.[a-z0-9_.]+)": (".*"),?$', block, re.M))  # noqa: E731
    english, spanish = lines(en), lines(es)
    assert sorted(english) == sorted(spanish)
    for key in [name for name in english if name.startswith(("ext.offices.create.", "ext.offices.import.plain.", "ext.offices.ia.rehearse", "ext.offices.ia.gate."))]:
        assert not re.search(r"\bmock\b|executor|ejecutor|orquestador|orchestrator", english[key] + spanish[key], re.I), key
    for name in ("create.js", "import.js"):
        assert not re.search(r"innerHTML|\bstyle=", (EXT / name).read_text(encoding="utf-8"))


EDGE_WALK = EDGE_RUN.split('  const main = ".offices-create')[0] + r"""
  const shotsDir = process.argv[4] || "";
  const { writeFile } = await import("node:fs/promises");
  const look = async (name) => {
    const seen = await evaluate(`(() => { const shown = (el) => el.getClientRects().length > 0;
      const controls = [...document.querySelectorAll(".offices-view .btn, .offices-view .tab, .offices-view summary, .offices-view textarea, .offices-view input:not([type=radio]), .offices-create a")].filter(shown);
      const box = (el) => el.getBoundingClientRect();
      const name = (el) => el.textContent.trim().slice(0, 40) || el.id || el.className;
      const small = controls.filter((el) => box(el).height < 43.9 || box(el).width < 43.9).map(name);
      const cut = controls.filter((el) => el.matches(".btn, .tab") && (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1)).map(name);
      const wide = [...document.querySelectorAll(".offices-view *")].filter(shown).filter((el) => box(el).right > innerWidth + 0.5).map((el) => el.className || el.localName).slice(0, 5);
      const place = (selector) => { const el = document.querySelector(selector); return el && shown(el) ? [box(el).left, box(el).top, box(el).right] : null; };
      const row = [...document.querySelectorAll(".offices-import-row-main .btn")].map((el) => ({ text: name(el), x: box(el).left, right: box(el).right, y: box(el).top, main: !el.classList.contains("secondary") }));
      const edge = document.querySelector(".offices-import-row-main")?.getBoundingClientRect();
      return { overflow: document.documentElement.scrollWidth - innerWidth, small, cut, wide, controls: controls.length, talk: place(".offices-create-talk"), office: place(".offices-create-draft"), row, end: edge?.right }; })()`);
    if (shotsDir) { const { data } = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true }); await writeFile(shotsDir + "/" + name + ".png", Buffer.from(data, "base64")); }
    return seen;
  };
  const cases = [], main = ".offices-create .btn:not(.secondary)", tab = async (n) => evaluate(`document.querySelectorAll(".offices-create .tab")[${n}]?.click()`);
  for (const width of [1280, 375]) for (const language of ["en", "es"]) {
    await send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: width < 600 });
    const shots = {}, tag = "t18-" + width + "-" + language + "-";
    await send("Page.navigate", { url: url + "?" + tag });
    await until(`location.search === "?${tag}" && Boolean(window.show) && document.readyState === "complete" && __SHEETS__`, "the page of " + tag);
    await evaluate(`window.show("simple", ${JSON.stringify(language)})`);
    await press(".offices-create-entry .btn"); await until(`document.querySelectorAll(".offices-create-choice").length > 0`, "the choices");
    await type("offices-create-text", "I bake bread and need the menu, the shop texts and the news of each week."); shots.tell = await look(tag + "1-tell");
    await press(main); await reply("window.cfg.first"); await until(`document.activeElement?.localName === "h4"`, "the draft"); shots.first = await look(tag + "2-first");
    await tab(0); await type("offices-create-correction", "Add someone who makes the website"); await until(`document.querySelector(${JSON.stringify(main)}).type === "submit"`, "the correction");
    await press(main); await until(`Boolean(document.querySelector(".offices-create-wait"))`, "the wait"); shots.wait = await look(tag + "3-wait");
    await reply("window.cfg.second"); await until(`document.activeElement?.matches(".offices-create-turn")`, "the answer in the conversation"); shots.talk = await look(tag + "4-talk");
    await tab(1); await until(`document.querySelectorAll(".offices-create-mark").length === 2`, "the marks"); shots.marks = await look(tag + "5-office");
    await evaluate(`document.querySelector(".offices-create-area .btn").click()`); await until(`document.activeElement?.id === "offices-create-edit-name"`, "the fields"); shots.edit = await look(tag + "6-edit");
    await evaluate(`[...document.querySelectorAll(".offices-create-edit .btn")].at(-1).click()`); await until(`!document.querySelector(".offices-create-edit")`, "the area again");
    await press(main); await reply("window.cfg.card"); await until(`document.activeElement?.matches(".offices-import-title")`, "the card"); shots.install = await look(tag + "7-install");
    if (width < 900) {
      await send("Page.navigate", { url: url + "?" + tag + "advice" });
      await until(`location.search === "?${tag}advice" && Boolean(window.show) && document.readyState === "complete" && __SHEETS__`, "the page again");
      await evaluate(`window.show("simple", ${JSON.stringify(language)})`);
      await press(".offices-create-entry .btn"); await until(`document.querySelectorAll(".offices-create-choice").length > 0`, "the choices again");
      await type("offices-create-text", "I bake bread and need someone who makes the website.");
      await press(main); await reply("window.cfg.second"); await until(`document.activeElement?.matches(".offices-create-turn")`, "the first answer, with something to read"); shots.advice = await look(tag + "8-first-with-advice");
    }
    cases.push({ width, language, shots });
  }
  console.log(JSON.stringify({ problems, cases }));
} finally { ws?.close(); await closeEdge(browser, port); }
""".replace("__SHEETS__", STYLES_IN_JS)


@needs_node
@needs_edge
def test_in_edge_the_two_columns_the_tabs_and_the_install_row_fit(tmp_path):
    answer = {"reason": "", "model": None, "tier": "app", "executor_id": "codex_cli", "draft": OFFICE, "coordinator": "Coordination", "limits": [], "notes": []}
    areas = [OFFICE["areas"][0], {**OFFICE["areas"][1], "purpose": "Writes and publishes the shop texts"}, OFFICE["areas"][2], area("Website")]
    config = {"options": [OLLAMA_OFF, CODEX], "first": answer, "card": PLAIN,
              "second": {**answer, "draft": {**OFFICE, "areas": areas}, "limits": ["Shop"], "notes": ["I did not look at your website: I cannot browse."],
                         "changes": {"added": ["Website"], "removed": [], "modified": [{"area": "Shop", "fields": ["purpose"]}]}}}

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path.split("?")[0] != "/ofat18.html":
                return super().do_GET()
            body = EDGE_PAGE.replace("__CFG__", json.dumps(config)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = EdgeServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(STATIC_DIR)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        done = subprocess.run([NODE, "--input-type=module", "-e", EDGE_WALK, f"http://127.0.0.1:{server.server_address[1]}/ofat18.html", str(EDGE),
                               str(tmp_path / "edge-profile"), os.environ.get("MAF_EDGE_SHOTS", "")],
                              capture_output=True, text=True, encoding="utf-8", timeout=200)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["problems"] == [] and len(out["cases"]) == 4
    for case in out["cases"]:
        where = (case["width"], case["language"])
        for moment, shot in case["shots"].items():
            assert shot["overflow"] <= 0 and shot["wide"] == shot["small"] == shot["cut"] == [] and shot["controls"] > 1, (*where, moment, shot)
        shots = case["shots"]
        if case["width"] == 1280:                        # side by side, the conversation on the left
            assert shots["talk"]["talk"][2] <= shots["talk"]["office"][0] and abs(shots["talk"]["talk"][1] - shots["talk"]["office"][1]) < 1.5, where
        else:                                            # one at a time
            assert shots["first"]["talk"] is None and shots["first"]["office"], where
            assert shots["advice"]["talk"] and shots["advice"]["office"] is None, where
            assert shots["talk"]["talk"] and shots["talk"]["office"] is None and shots["marks"]["office"], where
        row = shots["install"]["row"]
        assert len(row) == 3 and [item["main"] for item in row] == [True, False, False], where
        assert row == sorted(row, key=lambda item: (item["y"], item["x"])), where          # what is read first is seen first
        if case["width"] == 1280:
            assert len({item["y"] for item in row}) == 1 and shots["install"]["end"] - row[2]["right"] < 60, where
