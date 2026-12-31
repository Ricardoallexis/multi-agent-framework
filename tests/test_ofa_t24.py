# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T24: the person decides which areas are private before installing, and in the Privacy of an installed office each question
opens beside the control it came from.

The rules and both pages run in Node; what is installed is checked with the real service. Nothing here calls a real model."""
from __future__ import annotations

import json
import re

import pytest

from tests.test_gui9_launch import DOM_PRELUDE
from tests.test_ofa_t09 import GOOD, Scripted, _decide, service, world  # noqa: F401  (world is a fixture)
from tests.test_ofa_t11 import FOCUS, READERS, needs_node, run_node
from tests.test_ofa_t18 import EXT, OFFICE, area, page, talk

NO_PRIVATE = {**OFFICE, "areas": [area("Menu"), area("Shop")]}
TWO_PRIVATE = {**OFFICE, "areas": [area("Menu", sensitive=True), area("Shop"), area("News", sensitive=True)]}
MARKS = "const marks = () => office.state.answer.draft.areas.map((item) => item.sensitive), asked = () => m.privateAsked(office.state);"


# --- the rules -----------------------------------------------------------------------------------------------------------

@needs_node
def test_only_the_person_takes_a_mark_off_and_each_change_is_told():
    out = talk(MARKS + r"""
      await first();
      const start = { marks: marks(), asked: asked(), sent: sent.length };
      office.setPrivate([2], false); const off = { marks: marks(), asked: asked(), other: office.state.other, by: m.draftView(office.state.answer).areas.map((item) => item.mark) };
      office.setPrivate([2], false); const twice = office.state.turns.length;          // nothing to change: nothing is told
      office.setPrivate([0], true); const on = { marks: marks(), asked: asked() };     // whoever marks an area is not asked about it
      const said = { en: talks("en").slice(2).map((turn) => turn.text), es: talks("es").slice(2).map((turn) => turn.text) };
      office.setCorrection("Shorter"); office.ask(send, { correct: true });
      const previous = sent.at(-1).body.previous;
      console.log(JSON.stringify({ start, off, twice, on, said, total: sent.length, previous: [previous.areas.map((item) => item.sensitive), Object.keys(previous), Object.keys(previous.areas[0])] }));
    """)
    assert out["start"] == {"marks": [False, False, True], "asked": [2], "sent": 1}
    assert out["off"] == {"marks": [False, False, False], "asked": [], "other": None, "by": ["", "", "Edited by you"]} and out["twice"] == 3
    assert out["on"] == {"marks": [True, False, False], "asked": []}
    assert out["said"] == {"en": ["You removed the private mark from: News.", "You marked as private: Menu."],
                           "es": ["Quitaste la marca de privada a: News.", "Marcaste como privada: Menu."]}
    # a mark is one more edit of the same draft: nothing is sent for it and the draft gets no new field
    assert out["total"] == 2 and out["previous"] == [[True, False, False], ["name", "description", "areas"], list(area("Menu"))]


@needs_node
def test_the_two_answers_and_what_is_asked_again():
    out = talk(MARKS + r"""
      const none = { added: [], removed: [], modified: [] }, step = {};
      await first();
      office.answerPrivate(true); step.kept = [marks(), asked(), office.state.turns.length];
      await correct("Shorter", reply({}, { changes: none })); step.same = [marks(), asked()];
      office.startEdit(0); office.setEdit("name", "Food"); office.saveEdit(); step.renamed = asked();
      await correct("Add two", reply({ areas: [...draft.areas, { ...draft.areas[2], name: "Clients" }] }, { changes: none })); step.added = asked();
      office.answerPrivate(false); step.none = [marks(), asked()];
      office.setPrivate([0, 2], false);
      await correct("Mark them", reply({}, { changes: none })); step.back = [marks(), asked()];       // OFA-T28: marked again as they were, the «no» of the person counts
      office.answerPrivate(true); office.setText("Another job"); office.ask(send); sent.at(-1).resolve(reply()); await tick();
      step.another = asked();
      console.log(JSON.stringify(step));
    """, draft=TWO_PRIVATE)
    assert out["kept"] == [[True, False, True], [], 2]                    # leaving them private changes nothing in the draft
    assert out["same"] == [[True, False, True], []] and out["renamed"] == []
    # the answer brought «Menu» back under its old name and one more area: only what was not decided is asked
    assert out["added"] == [0, 3] and out["none"] == [[False, False, True, False], []]
    assert out["back"] == [[False, False, False], []] and out["another"] == [0, 2]      # and a new draft asks about both


@needs_node
def test_each_draft_keeps_its_own_marks_and_nothing_changes_while_it_waits_or_is_edited():
    out = talk(MARKS + r"""
      const none = { added: [], removed: [], modified: [] }, step = {};
      await first(); office.setPrivate([2], false);
      await correct("Shorter", reply({ areas: draft.areas.map((item) => ({ ...item, sensitive: false })) }, { changes: none }));
      office.setPrivate([1], true); step.second = marks();
      office.showOther(); step.first = marks();
      office.setPrivate([2], true); office.showOther(); step.again = marks();
      office.showOther(); step.kept = marks();
      const still = JSON.stringify(office.state.answer);
      office.startEdit(0); office.setPrivate([2], false); office.answerPrivate(false); step.editing = JSON.stringify(office.state.answer) === still;
      office.cancelEdit(); office.setCorrection("More"); office.ask(send, { correct: true });
      office.setPrivate([2], false); office.answerPrivate(false); step.waiting = JSON.stringify(office.state.answer) === still;
      console.log(JSON.stringify(step));
    """)
    assert out == {"second": [False, True, False], "first": [False, False, False], "again": [False, True, False], "kept": [False, False, True],
                   "editing": True, "waiting": True}


def test_a_correction_without_marks_keeps_them_private_where_the_person_did_not_take_them_off(world):  # noqa: F811
    plain = {**GOOD, "areas": [{**item, "name": name, "sensitive": False} for name, item in zip(("Menu", "Clients"), GOOD["areas"])]}
    decided = {**plain, "areas": [{**plain["areas"][0], "sensitive": True}, plain["areas"][1]]}     # marked «Menu», took «Clients» off
    result = service(world(adapter=Scripted(plain))).draft("Office request", previous=decided, correction="Shorter")
    assert result["reason"] == "" and [item["sensitive"] for item in result["draft"]["areas"]] == [True, False]


@needs_node
@pytest.mark.parametrize("marks", [[False, False], [True, False], [True, True]])
def test_what_the_installation_card_shows_is_what_is_installed(world, marks):  # noqa: F811
    made = world()
    draft = {**GOOD, "areas": [{**item, "name": name, "sensitive": mark} for name, item, mark in zip(("Menu", "Clients"), GOOD["areas"], marks)]}
    card = service(made).stage(draft, screen_language="en")
    shown = run_node("""const m = await import(__IMPORT__), ui = await import(__I18N__); await import(__EXT_I18N__); ui.setLanguage("en");
      console.log(JSON.stringify(m.plainCard(m.cardView(__CARD__)).touches));"""
                     .replace("__IMPORT__", json.dumps((EXT / "import-model.js").as_uri())), CARD=json.loads(json.dumps(card)))
    levels = ["sensitive" if mark else "normal" for mark in marks]
    assert [item["sensitivity"] for item in card["areas"]] == levels
    assert ["Menu (Sensitive)" in shown, "Clients (Sensitive)" in shown] == marks
    _decide(made, card["approval_id"])
    office = made.offices.install_staged(card["stage_id"], approval_id=card["approval_id"])["office"]["id"]
    assert [item["sensitivity"] for item in made.offices.get(office)["areas"]] == levels
    assert [item["sensitivity"] for item in made.offices.privacy(office)["areas"]] == levels


# --- the draft card ------------------------------------------------------------------------------------------------------

CARD_PAGE = r"""
  const ask = () => find(root, "offices-create-private-ask")[0], card = () => find(root, "offices-create-draft")[0];
  const areas = () => find(root, "offices-create-area").map(read);
  const mark = (index) => allElements(find(root, "offices-create-area")[index]).filter((n) => n.localName === "button" && hasClass(n, "btn"))[1];
  const note = () => read(card()).includes(text("create.private_note"));
  const using = () => document.activeElement === button(text("create.use"));
"""


@needs_node
@pytest.mark.parametrize("language,title,said,labels", [
    ("en", "Is there private data here?", ["Menu and News", "Codex or Claude will not be able to work there"], ["Yes, keep it private", "No, there is no private data"]),
    ("es", "¿Hay datos privados aquí?", ["Menu y News", "Codex o Claude no podrán trabajar ahí"], ["Sí, dejarlo en privado", "No, no hay datos privados"])])
def test_a_short_question_names_the_private_areas_and_blocks_nothing(language, title, said, labels):
    out = page(CARD_PAGE + r"""
      await drafted18();
      const shown = { text: read(ask()), role: ask().getAttribute("role"), buttons: allElements(ask()).filter((n) => n.localName === "button" && hasClass(n, "btn")).map(read), main: primary(), note: note() };
      const all = allElements(card()), order = [ask(), button(text("create.use"))].map((n) => all.indexOf(n));
      press(text("create.use")); await settle();
      console.log(JSON.stringify({ shown, order, body: waiting.at(-1).body.draft.areas.map((item) => item.sensitive) }));
    """, language, draft=TWO_PRIVATE)
    shown = out["shown"]
    assert title in shown["text"] and all(words in shown["text"] for words in said) and "Shop" not in shown["text"]
    assert shown["role"] == "group" and shown["buttons"] == labels and shown["note"] is False
    assert len(shown["main"]) == 1 and out["order"][0] < out["order"][1]
    assert out["body"] == [True, False, True]                             # without an answer they stay private


@needs_node
@pytest.mark.parametrize("keep", [True, False])
def test_either_answer_ends_the_question_and_goes_on_to_use_the_draft(keep):
    out = page(CARD_PAGE + r"""
      await drafted18(); const before = calls.length, turned = turns().length;
      press(text("create.private_ask." + (cfg.keep ? "keep" : "none"))); await settle();
      const after = { ask: Boolean(ask()), note: note(), using: using(), calls: calls.length - before, turns: turns().length - turned, areas: areas().map((words) => words.includes(text("create.private"))) };
      press(text("create.use")); await settle();
      console.log(JSON.stringify({ after, body: waiting.at(-1).body.draft.areas.map((item) => item.sensitive) }));
    """, draft=TWO_PRIVATE, keep=keep)
    marks = [keep, False, keep]
    assert out["after"] == {"ask": False, "note": keep, "using": True, "calls": 0, "turns": 0 if keep else 1, "areas": marks} and out["body"] == marks


@needs_node
def test_without_private_areas_nothing_is_asked_and_each_area_changes_both_ways():
    out = page(CARD_PAGE + r"""
      await drafted18();
      const look = () => ({ ask: Boolean(ask()), note: note(), label: read(mark(1)), name: mark(1).getAttribute("aria-label"), private: areas()[1].includes(text("create.private")), other: areas()[0].includes(text("create.private")) });
      const steps = [look()];
      for (const _ of [1, 2]) { mark(1).focus(); mark(1).emit("click"); await settle(); steps.push({ ...look(), focus: document.activeElement === mark(1) }); }
      press(text("create.edit.button")); await settle();
      console.log(JSON.stringify({ steps, locked: mark(1).disabled }));
    """, draft=NO_PRIVATE)
    off = {"ask": False, "note": False, "label": "Mark as private", "name": "Mark as private: Shop", "private": False, "other": False}
    on = {**off, "note": True, "label": "Remove the private mark", "name": "Remove the private mark: Shop", "private": True}
    assert out["steps"] == [off, {**on, "focus": True}, {**off, "focus": True}] and out["locked"] is True


# --- the Privacy of an installed office ----------------------------------------------------------------------------------

PRIVACY = DOM_PRELUDE + r"""
  document.addEventListener = () => {}; document.removeEventListener = () => {};
  const { setLanguage, t } = await import(__I18N__); await import(__EXT_I18N__);
  const { render, html } = await import(__PREACT__);
  const { PrivacyPanel } = await import(__PRIVACY__);
  const cfg = __CFG__; setLanguage(cfg.language || "en");
  const payload = { office: "demo", local_only: true, cloud: { allowed: false, source: "default" }, note: ["One line"],
    areas: ["Menu", "News"].map((name) => ({ id: name.toLowerCase(), sensitivity: "sensitive", local_only: true, data_class: "restricted", source: "office", cloud: { allowed: false, source: "default" }, cloud_effective: false })) };
  const calls = [];
  let hold = null;
  globalThis.fetch = async (path, options = {}) => {
    const url = String(path).split("/gui/api/").pop(), good = (body) => ({ ok: true, status: 200, json: async () => body });
    if (options.method !== "POST") return good(payload);
    calls.push([url, JSON.parse(options.body)]);
    if (hold) await hold;
    if (cfg.fail && url.endsWith(cfg.fail)) return { ok: false, status: 409, json: async () => ({ detail: { code: "x_code", message: "It could not be done" } }) };
    if (url.endsWith("-request")) return good({ approval_id: "ap1", sha256: "f1" });
    if (url.endsWith("/challenge")) return good({ code: "once", sha256: "f1" });
    return good(url.endsWith("/decision") ? {} : payload);
  };
  const root = document.createElement("div");
""" + FOCUS + READERS + r"""
  const text = (key, values) => t("ext.offices." + key, values);
  render(html`<${PrivacyPanel} token="token" officeId="demo" name="Demo" areas=${[{ id: "menu", name: "Menu" }, { id: "news", name: "News" }]} />`, root); await waitUntil(() => find(root, "offices-privacy-area").length === 2);
  const second = () => find(root, "offices-privacy-area")[1], first = () => find(root, "offices-privacy-office")[0];
  const inside = (from, name, at = 0) => allElements(from).filter((n) => n.localName === name)[at];
  const controls = { local: () => inside(first(), "input"), cloud: () => allElements(first()).find((n) => hasClass(n, "btn")),
    level: () => inside(second(), "select"), areaCloud: () => allElements(second()).find((n) => hasClass(n, "btn") && hasClass(n, "small")) };
  const change = async (which) => { const node = controls[which](); node.focus();
    if (which === "level") { node.value = "normal"; node.emit("change"); } else if (which === "local") { node.checked = false; node.emit("change"); } else node.emit("click");
    await settle(); };
  const question = () => find(root, "offices-privacy-confirm");
  const answer = async (label) => { const node = allElements(question()[0]).find((n) => n.localName === "button" && read(n) === text(label)); node.focus(); node.emit("click"); await settle(); };
  const block = (which) => (["local", "cloud"].includes(which) ? first() : second());
  // What comes right after the control, without its help: the next block that a person reads.
  const next = (which) => { let at = controls[which](); while (at.parentNode !== block(which)) at = at.parentNode;
    do at = at.nextSibling; while (at && !["offices-privacy-confirm", "message", "offices-meta"].some((name) => hasClass(at, name))); return at; };
"""


def privacy(body: str, **config):
    return run_node((PRIVACY + body + "\n  render(null, root);").replace("__PRIVACY__", json.dumps((EXT / "privacy.js").as_uri())), CFG=config)


WAYS = {"local": ("lower", None, "Lower the level for the entire office from Local only to Normal"),
        "cloud": ("cloud", None, "Allow cloud models throughout the office"),
        "level": ("lower", "news", "Lower the level for News from Sensitive to Normal"),
        "areaCloud": ("cloud", "news", "Allow cloud models for News")}


@needs_node
@pytest.mark.parametrize("which", WAYS)
def test_each_question_opens_beside_its_control_and_the_focus_goes_and_comes_back(which):
    kind, target, words = WAYS[which]
    out = privacy(r"""
      const which = cfg.which, step = {};
      await change(which);
      step.open = { count: question().length, beside: next(which) === question()[0], focus: document.activeElement === question()[0], tab: question()[0].getAttribute("tabIndex"), text: read(question()[0]), off: controls[which]().disabled };
      await answer("cancel");
      step.cancelled = { count: question().length, focus: document.activeElement === controls[which](), said: read(next(which)), calls: calls.splice(0) };
      await change(which); await answer(cfg.yes);
      step.done = { count: question().length, focus: document.activeElement === controls[which](), said: read(next(which)), calls: calls.splice(0) };
      console.log(JSON.stringify(step));
    """, which=which, yes="privacy.lower_level" if kind == "lower" else "privacy.allow_cloud")
    opened = out["open"]
    assert [opened["count"], opened["beside"], opened["focus"], opened["tab"], opened["off"]] == [1, True, True, "-1", True]
    assert words.lower() in opened["text"].lower()
    # today's record stays whole: one request, one code of one use and one decision for each answer; only a yes changes anything
    asked, code, decision = f"offices/demo/privacy/{kind}-request", "approvals/ap1/challenge", "approvals/ap1/decision"
    assert out["cancelled"]["count"] == 0 and out["cancelled"]["focus"] is True and "not" in out["cancelled"]["said"]
    assert [call[0] for call in out["cancelled"]["calls"]] == [asked, code, decision]
    assert out["cancelled"]["calls"][2][1] == {"code": "once", "decision": "reject"}
    assert out["done"]["count"] == 0 and out["done"]["focus"] is True and "updated" in out["done"]["said"]
    assert [call[0] for call in out["done"]["calls"]] == [asked, code, decision, f"offices/demo/privacy/{kind}"]
    assert out["done"]["calls"][2][1] == {"code": "once", "decision": "approve"}
    assert out["done"]["calls"][3][1] == {"area": target, "approval_id": "ap1"}


@needs_node
def test_a_change_that_fails_says_so_beside_the_control_and_keeps_the_question():
    asking = privacy(r"""
      await change("level");
      console.log(JSON.stringify([question().length, hasClass(next("level"), "error"), read(next("level")), document.activeElement === controls.level()]));
    """, fail="/lower-request")
    assert asking == [0, True, "It could not be done", True]
    deciding = privacy(r"""
      await change("level"); await answer("privacy.lower_level");
      const said = next("level");
      console.log(JSON.stringify([question().length, hasClass(said, "error"), read(said), document.activeElement === question()[0], calls.map((call) => call[0]).at(-1)]));
    """, fail="/decision")
    assert deciding == [1, True, "It could not be done", True, "approvals/ap1/decision"]


@needs_node
def test_the_focus_is_not_taken_from_someone_who_went_on():
    out = privacy(r"""
      let go; hold = new Promise((resolve) => { go = resolve; });
      await change("level"); find(root, "offices-privacy-head")[0].focus(); hold = null; go(); await settle();
      console.log(JSON.stringify([question().length, document.activeElement === find(root, "offices-privacy-head")[0]]));
    """)
    assert out == [1, True]


# --- texts ---------------------------------------------------------------------------------------------------------------

def test_the_texts_say_the_same_in_both_languages_and_no_longer_send_to_privacy_only():
    en, es = re.split(r"\nconst es = ", (EXT / "i18n.js").read_text(encoding="utf-8"), maxsplit=1)
    keys = lambda block: {key: value for key, value in re.findall(r'^  "ext\.offices\.create\.((?:private|talk\.(?:un)?marked)[a-z_.]*)": "(.*)",?$', block, re.M)}  # noqa: E731
    english, spanish = keys(en), keys(es)
    assert sorted(english) == sorted(spanish) == ["private", "private_ask.changed", "private_ask.keep", "private_ask.new", "private_ask.none", "private_ask.repeated",
                                                  "private_ask.text", "private_ask.title", "private_note", "private_off", "private_on", "talk.marked", "talk.unmarked"]
    assert "in the card of the area or, after installing, in Privacy" in english["private_note"]
    assert "en la tarjeta del área o, después de instalar, en Privacidad" in spanish["private_note"]
    assert "the mark stays" in english["private_ask.text"] and "la marca se queda" in spanish["private_ask.text"]
    help_en = (EXT / "help.js").read_text(encoding="utf-8")
    assert "Private data is set in Privacy after installing" not in help_en and "se cambian en Privacidad después de instalar" not in es
    assert '"offices.create_private"' in help_en and '"help.offices.create_private"' in es
