# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T28: what the person said about private data is kept when a draft is corrected. The question comes back only for an area that is
new, that is now asked for something else or whose name is repeated, and it says why.

The rules and the page run in Node; two tests read the answer of the real service, and one walks the page in Edge at 390 px with a
stand-in server. Nothing here starts a real app or calls a real model."""
from __future__ import annotations

import functools
import http.server
import json
import re
import subprocess
import threading
from pathlib import Path

import pytest

from edge_gate import EDGE, STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_ofa_t09 import Scripted, service, world  # noqa: F401  (world is a fixture)
from tests.test_ofa_t11 import EDGE_PAGE, EDGE_RUN, EXT, NODE, needs_node
from tests.test_ofa_t13 import CLAUDE, CODEX, COPILOT, OLLAMA_OFF, option
from tests.test_ofa_t18 import NO_CHANGES, OFFICE, area, page, talk

NAMES = ("Menu", "Shop", "News")
MARKED = {**OFFICE, "areas": [area(name, sensitive=True) for name in NAMES]}
# The words of the person before each correction, what the app gives back and what the page has then.
STEPS = r"""
  const marks = () => office.state.answer.draft.areas.map((item) => item.sensitive), asked = () => m.privateAsked(office.state);
  const named = () => asked().map((index) => office.state.answer.draft.areas[index].name);
  const why = (language = "en") => { ui.setLanguage(language); return m.privateReasons(office.state); };
  const look = () => ({ marks: marks(), asked: named(), why: why() });
  const none = { added: [], removed: [], modified: [] };
  const lines = () => talks("en").at(-1).lines.map((line) => line.text), badges = () => m.draftView(office.state.answer).areas.map((item) => item.mark);
  const again = (...names) => ({ changes: { ...none, modified: names.map((name) => ({ area: name, fields: ["sensitive"] })) } });
"""


def said(body: str, draft=MARKED, **values):
    return talk(STEPS + body, draft=draft, **values)


# --- the rules -----------------------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("button", [False, True])
def test_a_no_is_kept_when_the_app_marks_the_same_areas_again_and_only_the_new_one_is_asked(button):
    out = said(r"""
      await first(); const start = look();
      if (__BUTTON__) for (const index of [0, 1, 2]) office.setPrivate([index], false); else office.answerPrivate(false);
      const answered = look();
      await correct("Shorter", reply({}, again("Menu", "Shop", "News")));
      const same = { ...look(), lines: lines(), badges: badges(), before: office.state.turns.at(-1).reply.draft.areas.map((item) => item.sensitive) };
      const clients = { ...draft.areas[0], name: "Clients", asks: "Which client?" };
      await correct("Add clients", reply({ areas: [...draft.areas, clients] }, { changes: { ...again("Menu", "Shop", "News").changes, added: ["Clients"] } }));
      const added = { ...look(), es: why("es"), lines: lines(), badges: badges() };
      const previous = sent.at(-1).body.previous;
      await correct("Shorter still", reply({ areas: [...draft.areas, clients] }, again("Menu", "Shop", "News")));
      console.log(JSON.stringify({ start, answered, same, added, later: look(), keys: [Object.keys(previous), Object.keys(previous.areas[0]), previous.areas.map((item) => item.sensitive)] }));
    """, BUTTON=button)
    assert out["start"] == {"marks": [True] * 3, "asked": list(NAMES), "why": []}          # a first draft: there is no «again» to explain
    assert out["answered"] == {"marks": [False] * 3, "asked": [], "why": []}
    assert out["same"] == {"marks": [False] * 3, "asked": [], "why": [], "lines": ["Nothing changed."], "badges": ["", "", ""], "before": [False] * 3}
    assert out["added"] == {"marks": [False, False, False, True], "asked": ["Clients"],
                            "why": ["You are asked because this is new in the draft: Clients."],
                            "es": ["Se pregunta por lo que es nuevo en el borrador: Clients."], "lines": ["Added: Clients."], "badges": ["", "", "", "New"]}
    # without an answer the new one is asked about again, for the same reason, and the others are still left out
    assert out["later"] == {**{key: out["added"][key] for key in ("marks", "asked", "why")}}
    # what is sent has no new field
    assert out["keys"] == [["name", "description", "areas"], list(area("Menu")), [False] * 3]


@needs_node
@pytest.mark.parametrize("who", ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli", "model"])
def test_the_rule_is_the_same_for_every_app_and_for_a_model(who):
    ready = [CLAUDE, CODEX, COPILOT, option("antigravity_cli", models=["gemini-a"]), option("ollama")]
    out = said(r"""
      await office.loadOptions(async () => ({ options: __READY__ })); office.choose(__WHO__);
      if (__WHO__ === "copilot_cli") office.chooseModel("gpt-b");
      const from = __WHO__ === "model" ? {} : { tier: "app", model: null, executor_id: __WHO__ };
      office.setText("I sell bread"); office.ask(send); sent.at(-1).resolve(reply({}, from)); await tick();
      office.answerPrivate(false);
      await correct("Shorter", reply({}, { ...from, ...again("Menu", "Shop", "News") }));
      console.log(JSON.stringify({ ...look(), lines: lines(), to: sent.at(-1).body.executor_id || "model" }));
    """, READY=ready, WHO=who)
    assert out == {"marks": [False] * 3, "asked": [], "why": [], "lines": ["Nothing changed."], "to": who}


@needs_node
def test_an_area_that_is_now_asked_for_something_else_is_asked_about_again():
    out = said(r"""
      const step = {}, other = draft.areas.map((item, index) => (index === 1 ? { ...item, asks: "Which client?" } : item));
      await first(); office.answerPrivate(false);
      await correct("The shop is for clients", reply({ areas: other }, { changes: { ...none, modified: [{ area: "Menu", fields: ["sensitive"] }, { area: "Shop", fields: ["asks", "sensitive"] }, { area: "News", fields: ["sensitive", "rules"] }] } }));
      step.other = { ...look(), es: why("es"), lines: lines(), badges: badges() };
      await correct("Shorter", reply({ areas: other }, again("Menu", "News"))); step.waits = look();
      await correct("As before", reply({}, { changes: { ...none, modified: [{ area: "Shop", fields: ["asks"] }] } })); step.back = look();
      office.answerPrivate(false);
      await correct("Shorter", reply({}, again("Shop"))); step.answered = look();
      console.log(JSON.stringify(step));
    """)
    changed = {"marks": [False, True, False], "asked": ["Shop"], "why": ["You are asked because what you ask for changed in: Shop."]}
    assert out["other"] == {**changed, "es": ["Se pregunta porque cambió lo que se pide en: Shop."],
                            # the two whose «no» was kept say nothing of private data; the one that is asked about does
                            "lines": ["Changed “Shop”: what you ask it for and private data.", "Changed “News”: rules."],
                            "badges": ["", "Changed: what you ask it for and private data", "Changed: rules"]}
    assert out["waits"] == changed
    # the mark came back and was not answered: that it is asked for the first thing again does not take it off
    assert out["back"] == changed
    assert out["answered"] == {"marks": [False] * 3, "asked": [], "why": []}


@needs_node
def test_an_app_that_changes_the_request_without_a_mark_does_not_carry_the_answer_to_the_new_one():
    out = said(r"""
      const step = {}, other = (mark) => draft.areas.map((item, index) => ({ ...item, sensitive: mark, ...(index === 1 ? { asks: "Which client?" } : {}) }));
      await first(); office.answerPrivate(false);
      await correct("The shop is for clients", reply({ areas: other(false) }, { changes: { ...none, modified: [{ area: "Shop", fields: ["asks"] }] } })); step.quiet = look();
      await correct("Shorter", reply({ areas: other(true) }, again("Menu", "Shop", "News"))); step.marked = look();
      console.log(JSON.stringify(step));
    """)
    assert out["quiet"] == {"marks": [False] * 3, "asked": [], "why": []}
    assert out["marked"] == {"marks": [False, True, False], "asked": ["Shop"], "why": ["You are asked because what you ask for changed in: Shop."]}


@needs_node
def test_with_a_doubt_the_mark_stays_and_the_person_is_asked():
    out = said(r"""
      const step = {}, [menu, shop, news] = draft.areas, twin = { ...menu, asks: "What other menu?" };
      const start = async (areas) => { office.finish(); office.setText("I sell bread"); office.ask(send); sent.at(-1).resolve(reply({ areas })); await tick(); };
      await start([menu, shop, news]); office.answerPrivate(false);                       // the app gave another name to one of them
      await correct("Rename", reply({ areas: [{ ...menu, name: "Food" }, shop, news] }, { changes: { ...none, added: ["Food"], removed: ["Menu"] } })); step.renamed = look();
      await start([menu, twin, news]); office.answerPrivate(false); const both = marks(); // two with the same name, answered and given back as they were
      await correct("Shorter", reply({ areas: [menu, twin, news] }, again("Menu", "Menu", "News"))); step.twins = { both, ...look(), es: why("es"), lines: lines() };
      await start([menu, shop, news]); office.answerPrivate(false);                       // one became two
      await correct("Two menus", reply({ areas: [menu, shop, news, twin] }, { changes: { ...none, added: ["Menu"] } })); step.split = look();
      await start([menu, twin, news]); office.answerPrivate(false);                       // two became one
      await correct("One menu", reply({ areas: [menu, news] }, { changes: { ...none, removed: ["Menu"] } })); step.joined = look();
      await start([{ ...menu, sensitive: false }, shop, news]); office.answerPrivate(false); // «Menu» was not in the question
      await correct("Shorter", reply({ areas: [menu, shop, news] }, again("Menu", "Shop", "News"))); step.never = { ...look(), lines: lines() };
      await start([menu, shop, news]);                                                    // nobody answered: nothing is explained and nothing is taken off
      await correct("Shorter", reply({}, { changes: none })); step.silent = look();
      console.log(JSON.stringify(step));
    """)
    assert out["renamed"] == {"marks": [True, False, False], "asked": ["Food"], "why": ["You are asked because this is new in the draft: Food."]}
    repeated = "You are asked because more than one area has or had this name: Menu."
    assert out["twins"] == {"both": [False] * 3, "marks": [True, True, False], "asked": ["Menu", "Menu"], "why": [repeated],
                            "es": ["Se pregunta porque hay o había más de un área con este nombre: Menu."],
                            "lines": ["Changed “Menu”: private data.", "Changed “Menu”: private data."]}
    assert out["split"] == {"marks": [True, False, False, True], "asked": ["Menu", "Menu"], "why": [repeated]}
    assert out["joined"] == {"marks": [True, False], "asked": ["Menu"], "why": [repeated]}
    assert out["never"] == {"marks": [True, False, False], "asked": ["Menu"], "why": [], "lines": ["Changed “Menu”: private data."]}
    assert out["silent"] == {"marks": [True] * 3, "asked": list(NAMES), "why": []}


@needs_node
def test_a_yes_is_never_undone_by_an_older_no():
    out = said(r"""
      const step = {}, other = draft.areas.map((item, index) => (index === 1 ? { ...item, asks: "Which client?" } : item));
      await first(); office.answerPrivate(false);
      await correct("The shop is for clients", reply({ areas: other }, again("Menu", "News")));
      office.answerPrivate(true); step.kept = look();                                      // «Shop» stays private with its new request
      await correct("As before", reply({}, again("Menu", "News"))); step.same = look();
      office.setPrivate([0], true); step.said = office.state.answer.not_private;           // the button puts a mark back and forgets that «no»
      await correct("Shorter", reply({}, again("News"))); step.button = look();
      console.log(JSON.stringify(step));
    """)
    assert out["kept"] == out["same"] == {"marks": [False, True, False], "asked": [], "why": []}
    assert out["button"] == {"marks": [True, True, False], "asked": [], "why": []} and out["said"] == {"1": "What Shop?", "2": "What News?"}


@needs_node
def test_going_back_and_an_edit_by_hand_keep_the_answer():
    out = said(r"""
      const step = {};
      await first(); office.answerPrivate(false);
      const clients = { ...draft.areas[0], name: "Clients" };
      await correct("Add clients", reply({ areas: [...draft.areas, clients] }, { changes: { ...again("Menu", "Shop", "News").changes, added: ["Clients"] } }));
      office.showOther(); step.back = look();
      office.showOther(); step.forth = look();
      office.showOther(); office.setCorrection("");
      await correct("From the first", reply({}, again("Menu", "Shop", "News"))); step.corrected = look();
      office.startEdit(0); office.setEdit("name", "Food"); office.setEdit("purpose", "Other"); office.saveEdit();
      office.startEdit(1); office.setEdit("asks", " Which shop? "); office.saveEdit(); step.edited = look();
      const food = { ...draft.areas[0], name: "food", purpose: "Other" }, shop = { ...draft.areas[1], asks: "Which shop?" };
      await correct("Shorter", reply({ areas: [food, shop, draft.areas[2]] }, again("food", "Shop", "News"))); step.kept = { ...look(), lines: lines() };
      await correct("The old name", reply({ areas: [draft.areas[0], shop, draft.areas[2]] }, { changes: { ...none, added: ["Menu"], removed: ["food"] } })); step.old = look();
      console.log(JSON.stringify(step));
    """)
    nothing = {"marks": [False] * 3, "asked": [], "why": []}
    assert out["back"] == out["corrected"] == out["edited"] == nothing
    assert out["forth"] == {"marks": [False, False, False, True], "asked": ["Clients"], "why": ["You are asked because this is new in the draft: Clients."]}
    # the answer went to the name and to the request the person wrote by hand, not to the ones before
    assert out["kept"] == {**nothing, "lines": ["Nothing changed."]}
    assert out["old"] == {"marks": [True, False, False], "asked": ["Menu"], "why": ["You are asked because this is new in the draft: Menu."]}


@needs_node
def test_a_new_draft_forgets_the_answers_and_nothing_is_stored():
    out = said(r"""
      const stored = []; globalThis.localStorage = { getItem: () => null, setItem: (...values) => stored.push(values), removeItem() {} };
      const step = {};
      await first(); office.answerPrivate(false);
      office.setText("Another job"); office.ask(send); sent.at(-1).resolve(reply()); await tick(); step.another = look();
      await correct("Shorter", reply({}, { changes: none })); step.corrected = look();
      office.finish(); await first(); step.installed = look();
      const reloaded = m.createOfficeDraft();
      console.log(JSON.stringify({ ...step, stored, reloaded: [reloaded.state.answer, m.privateAsked(reloaded.state), m.privateReasons(reloaded.state)] }));
    """)
    assert out["another"] == out["corrected"] == out["installed"] == {"marks": [True] * 3, "asked": list(NAMES), "why": []}
    assert out["stored"] == [] and out["reloaded"] == [None, [], []]


# --- the real service ----------------------------------------------------------------------------------------------------

@needs_node
def test_the_comparison_of_the_real_service_no_longer_tells_a_mark_that_was_not_kept(world):  # noqa: F811
    shorter = {**MARKED, "areas": [{**item, "purpose": "Shorter"} if item["name"] == "News" else item for item in MARKED["areas"]] + [area("Clients", sensitive=True)]}
    decided = {**MARKED, "areas": [{**item, "sensitive": False} for item in MARKED["areas"]]}
    real = json.loads(json.dumps(service(world(adapter=Scripted(shorter))).draft("Office request", previous=decided, correction="Shorter")))
    assert real["reason"] == "" and [item["sensitive"] for item in real["draft"]["areas"]] == [True] * 4      # the server does not know the «no»
    assert real["changes"]["modified"] == [{"area": "Menu", "fields": ["sensitive"]}, {"area": "Shop", "fields": ["sensitive"]},
                                           {"area": "News", "fields": ["purpose", "sensitive"]}]
    out = said(r"""
      await first(); office.answerPrivate(false);
      await correct("Shorter", __REAL__);
      const areas = office.state.answer.draft.areas;
      console.log(JSON.stringify({ ...look(), lines: lines(), badges: badges(), areas }));
    """, REAL=real)
    assert out["marks"] == [False, False, False, True] and out["asked"] == ["Clients"]
    assert out["lines"] == ["Added: Clients.", "Changed “News”: what it does."] and out["badges"] == ["", "", "Changed: what it does", "New"]
    assert [{**item, "sensitive": True} for item in out["areas"]] == real["draft"]["areas"]                   # only the mark is touched


@needs_node
def test_an_area_renamed_by_the_real_service_stays_private_until_the_person_says(world):  # noqa: F811
    renamed = {**MARKED, "areas": [{**MARKED["areas"][0], "name": "Food", "sensitive": False}, *MARKED["areas"][1:]]}
    decided = {**MARKED, "areas": [MARKED["areas"][0], *({**item, "sensitive": False} for item in MARKED["areas"][1:])]}      # «Menu» was left private
    real = json.loads(json.dumps(service(world(adapter=Scripted(renamed))).draft("Office request", previous=decided, correction="Rename it")))
    out = said(r"""
      await first(); office.setPrivate([1, 2], false); office.answerPrivate(true);
      await correct("Rename it", __REAL__);
      console.log(JSON.stringify(look()));
    """, REAL=real)
    assert out == {"marks": [True, False, False], "asked": ["Food"], "why": ["You are asked because this is new in the draft: Food."]}


# --- the page ------------------------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("language,why", [("en", "You are asked because this is new in the draft: Clients."),
                                          ("es", "Se pregunta por lo que es nuevo en el borrador: Clients.")])
def test_the_question_names_only_the_new_area_and_says_why(language, why):
    out = page(r"""
      const ask = () => find(root, "offices-create-private-ask")[0], said = () => read(turns().at(-1));
      const answerNo = async () => { press(text("create.private_ask.none")); await settle(); };
      const marked = (...names) => ({ ...none, modified: names.map((name) => ({ area: name, fields: ["sensitive"] })) });
      await drafted18(); const first = read(ask()); await answerNo(); const gone = Boolean(ask());
      await correct18("Shorter", reply({}, { changes: marked("Menu", "Shop", "News") })); const same = { ask: Boolean(ask()), said: said(), areas: find(root, "offices-create-area").map(read), badges: find(root, "offices-create-mark").length };
      await correct18("Add clients", reply({ areas: [...cfg.draft.areas, { ...cfg.draft.areas[0], name: "Clients" }] }, { changes: { ...marked("Menu", "Shop", "News"), added: ["Clients"] } }));
      const added = read(ask()), told = said(); await answerNo();
      press(text("create.use")); await settle();
      console.log(JSON.stringify({ first, gone, same, added, told, after: Boolean(ask()), data: text("create.field.sensitive"), mark: text("create.private"), body: waiting.at(-1).body.draft.areas.map((item) => item.sensitive) }));
    """, language, options=(OLLAMA_OFF, CLAUDE), draft=MARKED)
    assert all(name in out["first"] for name in NAMES) and why.split(":")[0] not in out["first"] and out["gone"] is False
    assert out["same"]["ask"] is False
    assert out["data"] not in out["same"]["said"] and out["data"] not in out["told"]
    assert not any(out["mark"] in words for words in out["same"]["areas"]) and out["same"]["badges"] == 0
    assert why in out["added"] and not any(name in out["added"] for name in NAMES)
    assert out["after"] is False and out["body"] == [False] * 4


# --- texts ---------------------------------------------------------------------------------------------------------------

def test_the_texts_are_in_both_languages_and_the_list_says_it_is_loading():
    en, es = re.split(r"\nconst es = ", (EXT / "i18n.js").read_text(encoding="utf-8"), maxsplit=1)
    lines = lambda block: dict(re.findall(r'^  "(ext\.offices\.(?:loading|create\.private_ask\.[a-z_]+))": "(.*)",?$', block, re.M))  # noqa: E731
    english, spanish = lines(en), lines(es)
    assert sorted(english) == sorted(spanish) and {"new", "changed", "repeated"} <= {key.rsplit(".", 1)[1] for key in english}
    assert english["ext.offices.loading"] == "Loading your offices…" and spanish["ext.offices.loading"] == "Cargando tus oficinas…"
    help_en = (EXT / "help.js").read_text(encoding="utf-8")
    assert "your answer is kept when you correct the draft" in help_en and "tu respuesta se conserva al corregir el borrador" in es


# --- in Edge -------------------------------------------------------------------------------------------------------------

EDGE_WALK = EDGE_RUN.split("  const measure = `")[0] + r"""
  const type = (id, value) => evaluate(`(() => { const el = document.getElementById(${JSON.stringify(id)}); el.value = ${JSON.stringify(value)}; el.dispatchEvent(new Event("input", { bubbles: true })); })()`);
  const press = async (selector) => { await until(`Boolean(document.querySelector(${JSON.stringify(selector)})) && !document.querySelector(${JSON.stringify(selector)}).disabled`, selector);
    await evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); el.focus(); el.click(); })()`); };
  const reply = async (expression) => { await until("window.waiting.length > 0", "a request"); await evaluate(`window.waiting.shift()(${expression})`); };
  const tab = (n) => evaluate(`document.querySelectorAll(".offices-create .tab")[${n}].click()`);
  const main = ".offices-create .btn:not(.secondary)", ASK = ".offices-create-private-ask", cases = [];
  const look = () => evaluate(`(() => { const shown = (el) => el.getClientRects().length > 0, box = (el) => el.getBoundingClientRect();
    const ask = document.querySelector(".offices-create-private-ask"), controls = [...document.querySelectorAll(".offices-create-draft .btn, .offices-create-draft summary")].filter(shown);
    return { ask: ask ? [...ask.querySelectorAll("p")].map((el) => el.innerText.trim()) : null, seen: Boolean(ask && shown(ask)),
      marks: [...document.querySelectorAll(".offices-create-area .offices-create-private")].map((el) => el.classList.contains("is-private")),
      badges: [...document.querySelectorAll(".offices-create-area")].map((el) => el.querySelector(".offices-create-mark")?.innerText || ""),
      said: [...document.querySelectorAll(".offices-create-turn.is-answer")].at(-1).textContent, overflow: document.documentElement.scrollWidth - innerWidth,
      small: controls.filter((el) => box(el).height < 43.9 || box(el).width < 43.9).map((el) => el.innerText.slice(0, 40)),
      wide: [...document.querySelectorAll(".offices-view *")].filter(shown).filter((el) => box(el).right > innerWidth + 0.5).map((el) => el.className || el.localName).slice(0, 5) }; })()`);
  const no = async () => { await evaluate(`document.querySelectorAll("${ASK} .btn")[1].click()`); await until(`!document.querySelector("${ASK}")`, "the question to end"); };
  const correct = async (words, answer) => { await tab(0); await type("offices-create-correction", words); await until(`document.querySelector(${JSON.stringify(main)}).type === "submit"`, "the correction");
    await press(main); await reply(answer); await until(`document.activeElement?.matches(".offices-create-turn")`, "the answer"); await tab(1); };
  for (const language of ["en", "es"]) {
    const shots = {};
    await evaluate(`window.show("simple", ${JSON.stringify(language)})`);
    await press(".offices-create-entry .btn"); await until(`document.querySelectorAll(".offices-create-choice").length > 0`, "the choices");
    await type("offices-create-text", "I bake bread"); await press(main); await reply("window.cfg.first");
    await until(`Boolean(document.querySelector("${ASK}"))`, "the question"); shots.first = await look();
    await no(); await correct("Shorter", "window.cfg.same"); shots.same = await look();
    await correct("Add clients", "window.cfg.added"); await until(`Boolean(document.querySelector("${ASK}"))`, "the question about the new one"); shots.added = await look();
    await no(); await correct("The shop is for clients", "window.cfg.other"); await until(`Boolean(document.querySelector("${ASK}"))`, "the question about the changed one"); shots.other = await look();
    cases.push({ language, shots });
  }
  console.log(JSON.stringify({ problems, cases }));
} finally { ws?.close(); await closeEdge(browser, port); }
""".replace("__STYLES__", STYLES_IN_JS.replace('"', '\\"'))


@needs_node
@needs_edge
def test_in_edge_a_correction_asks_only_about_what_is_new_or_changed(tmp_path):
    clients = area("Clients" * 12, asks="Which client?", sensitive=True)                  # a long name: the question still fits
    fields = [{"area": name, "fields": ["sensitive"]} for name in NAMES]
    answer = {"reason": "", "model": "small", "tier": "local", "draft": MARKED, "coordinator": "Coordination", "limits": [], "notes": []}
    more = {**MARKED, "areas": [*MARKED["areas"], clients]}
    other = {**MARKED, "areas": [MARKED["areas"][0], {**MARKED["areas"][1], "asks": "Which client?"}, MARKED["areas"][2], clients]}
    config = {"first": answer, "same": {**answer, "changes": {**NO_CHANGES, "modified": fields}},
              "added": {**answer, "draft": more, "changes": {**NO_CHANGES, "added": [clients["name"]], "modified": fields}},
              "other": {**answer, "draft": other, "changes": {**NO_CHANGES, "modified": [
                  fields[0], {"area": "Shop", "fields": ["asks", "sensitive"]}, fields[2], {"area": clients["name"], "fields": ["sensitive"]}]}}}

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path != "/ofat28.html":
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
        done = subprocess.run([NODE, "--input-type=module", "-e", EDGE_WALK, f"http://127.0.0.1:{server.server_address[1]}/ofat28.html",
                               str(EDGE), str(tmp_path / "edge-profile")], capture_output=True, text=True, encoding="utf-8", timeout=150)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["problems"] == [] and [case["language"] for case in out["cases"]] == ["en", "es"]
    words = {"en": ("You are asked because this is new in the draft: ", "You are asked because what you ask for changed in: Shop.", "private data"),
             "es": ("Se pregunta por lo que es nuevo en el borrador: ", "Se pregunta porque cambió lo que se pide en: Shop.", "datos privados")}
    for case in out["cases"]:
        (new, changed, data), shots = words[case["language"]], case["shots"]
        assert len(shots["first"]["ask"]) == 2 and all(name in shots["first"]["ask"][1] for name in NAMES)
        assert shots["same"]["ask"] is None and shots["same"]["marks"] == [False] * 3 and shots["same"]["badges"] == [""] * 3 and data not in shots["same"]["said"]
        assert shots["added"]["ask"][2:] == [f"{new}{clients['name']}."] and "Menu" not in shots["added"]["ask"][1] and shots["added"]["marks"] == [False, False, False, True]
        assert shots["other"]["ask"][2:] == [changed] and clients["name"] not in shots["other"]["ask"][1] and shots["other"]["marks"] == [False, True, False, False]
        for moment, shot in shots.items():
            assert shot["seen"] is (moment != "same") and shot["overflow"] <= 0 and shot["wide"] == shot["small"] == [], (case["language"], moment, shot)
