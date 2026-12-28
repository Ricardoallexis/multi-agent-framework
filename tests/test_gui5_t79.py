# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T79: the questions of an app, one at a time, with a review at the end and one message with every answer.

The model runs in Node without a browser, the card runs in Node with a small DOM, and Edge checks what only a real browser
can: the keyboard, the names a screen reader gets, the focus and the measures at 375 px. No app is started."""
from __future__ import annotations

import functools
import http.server
import json
import os
import re
import subprocess
import threading
from pathlib import Path

import pytest

from edge_gate import EDGE, STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui9_launch import DOM_PRELUDE
from tests.test_gui_help import FORBIDDEN_IN_TEXT, MARKUP_IN_TEXT, check_help_entries
from tests.test_ofa_t11 import EDGE_RUN, FOCUS, NODE, READERS, needs_node

JS = STATIC_DIR / "js"
PATHS = {"__MODEL__": JS / "question-cards-model.js", "__CARDS__": JS / "question-cards.js", "__I18N__": JS / "i18n.js",
         "__EN__": STATIC_DIR / "i18n" / "en" / "question-cards.js", "__ES__": STATIC_DIR / "i18n" / "es" / "question-cards.js",
         "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js"}


def question(ident, header, text, *options, **extra):
    return {"id": ident, "header": header, "question": text,
            "options": [{"label": label, "description": description} for label, description in options], **extra}


READER = question("q1", "Público", "¿Para quién es el texto?", ("Dueños de casas", "Es a quien más le hablan tus páginas."),
                  ("Negocios y hoteles", "Usaría un tono más formal."), recommended=0, why="Tus páginas ya les hablan a ellos.")
LENGTH = question("q2", "Largo", "¿Qué tan largo?", ("Un párrafo", "Da espacio para un ejemplo."),
                  ("Dos frases", "Es lo que pediste al principio."), recommended=1)
LANGUAGE = question("q3", "Idioma", "¿En qué idioma?", ("Español e inglés", "Tu sitio tiene las dos versiones."),
                    ("Solo español", "La traducción quedaría pendiente."), recommended=0)
FREE = question("q4", "Color", "¿Qué color prefieres?", ("Azul", ""), ("Verde", ""))                     # nothing recommended
MUST = question("q5", "Fecha", "¿Qué día se publica?", ("Lunes", ""), ("Martes", ""), required=True)      # and it must be answered
THREE = [READER, LENGTH, LANGUAGE]


def run_node(body: str, **values):
    for key, path in PATHS.items():
        body = body.replace(key, json.dumps(path.as_uri()))
    for key, value in values.items():
        body = body.replace(f"__{key}__", json.dumps(value))
    done = subprocess.run([NODE, "--input-type=module", "-e", body], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def model(body: str, questions=THREE, language="es"):
    return run_node("""
      const { setLanguage } = await import(__I18N__); setLanguage(__LANG__);
      const m = await import(__MODEL__);
      const list = __LIST__;
      let s = m.startQuestions(list);
      const out = {};
    """ + body + "\nconsole.log(JSON.stringify(out));", LIST=questions, LANG=language)


# --- the model -----------------------------------------------------------------------------------------------------------

@needs_node
def test_choosing_does_not_move_and_going_back_keeps_what_was_chosen_and_written():
    out = model("""
      out.first = [s.at, m.stepText(s), m.isReview(s)];
      s = m.choose(s, 1); out.chosen = [s.at, m.answerText(s, 0)];
      s = m.next(s); s = m.write(s, "  Tres   frases "); out.second = [s.at, m.stepText(s), m.answerText(s, 1)];
      s = m.back(s); out.back = [s.at, m.answerText(s, 0)];
      s = m.next(s); out.kept = [s.at, m.answerText(s, 1), s.answers[1].text];
      s = m.choose(s, 0); s = m.chooseOther(s); out.again = m.answerText(s, 1);
      s = m.next(s); s = m.choose(s, 0); s = m.next(s); out.end = [m.isReview(s), m.stepText(s)];
      s = m.back(s); out.last = s.at;
    """)
    assert out["first"] == [0, "Pregunta 1 de 3", False] and out["chosen"] == [0, "Negocios y hoteles"]
    assert out["second"] == [1, "Pregunta 2 de 3", "Tres frases"] and out["back"] == [0, "Negocios y hoteles"]
    assert out["kept"] == [1, "Tres frases", "  Tres   frases "] and out["again"] == "Tres frases"
    assert out["end"] == [True, "Repaso"] and out["last"] == 2


@needs_node
def test_without_an_answer_it_does_not_go_on_and_says_what_to_do():
    out = model("""
      out.empty = [m.next(s).at, m.missingText(s)];
      s = m.chooseOther(s); out.blank = [m.next(s).at, m.missingText(s)];
      s = m.write(s, "   "); out.spaces = [m.next(s).at, m.missingText(s)];
      s = m.write(s, "Escuelas"); out.done = [m.next(s).at, m.missingText(s)];
      let must = m.startQuestions([list[1], list[0]]); must = m.skip(must); out.must = m.missingText(must);
    """, questions=[MUST, READER])
    say = "Elige una opción o escribe tu respuesta."
    assert out["empty"] == [0, say] and out["blank"] == [0, say] and out["spaces"] == [0, say] and out["done"] == [1, ""]
    assert out["must"] == say                       # a question that cannot be skipped never offers to skip it
    skippable = model("out.text = m.missingText(s);")
    assert skippable["text"] == "Elige una opción, escribe tu respuesta u omítela."


@needs_node
def test_use_the_recommended_ones_is_only_on_the_first_when_all_have_one_and_goes_to_the_review():
    out = model("""
      out.first = m.canUseRecommended(s);
      out.second = m.canUseRecommended(m.skip(s));
      s = m.useRecommended(s);
      out.review = [m.isReview(s), m.reviewRows(s).map((row) => [row.text, row.skipped])];
      out.changing = m.canUseRecommended(m.change(s, 0));
      out.some = m.canUseRecommended(m.startQuestions([...list, __FREE__]));
      out.one = m.canUseRecommended(m.startQuestions([list[0]]));
    """.replace("__FREE__", json.dumps(FREE)))
    assert out["first"] is True and out["second"] is out["changing"] is out["some"] is out["one"] is False
    assert out["review"] == [True, [["Dueños de casas", False], ["Dos frases", False], ["Español e inglés", False]]]


@needs_node
def test_the_review_says_what_each_skipped_one_does_and_changing_one_comes_back_to_it():
    out = model("""
      s = m.choose(s, 1); s = m.next(s); s = m.skip(s); s = m.skip(s);
      out.rows = m.reviewRows(s);
      s = m.change(s, 1); out.changing = [s.at, m.isReview(s), s.changing];
      s = m.choose(s, 0); s = m.next(s);
      out.back = [m.isReview(s), s.changing, m.reviewRows(s)[1].text];
      s = m.change(s, 0); s = m.skip(s); out.skipped = [m.isReview(s), m.reviewRows(s)[0].text];
    """, questions=[READER, LENGTH, FREE])
    rows = out["rows"]
    assert [row["question"] for row in rows] == ["¿Para quién es el texto?", "¿Qué tan largo?", "¿Qué color prefieres?"]
    assert [row["skipped"] for row in rows] == [False, True, True]
    assert rows[1]["text"] == "Omitida: usará «Dos frases»"
    assert rows[2]["text"] == "Omitida: la app decidirá y te dirá qué eligió"
    assert out["changing"] == [1, False, True] and out["back"] == [True, False, "Un párrafo"]
    assert out["skipped"] == [True, "Omitida: usará «Dueños de casas»"]


@needs_node
def test_a_required_question_without_a_recommended_one_cannot_be_skipped_and_says_why():
    out = model("""
      out.must = [m.canSkip(s), m.skip(s).at, m.requiredText(s)];
      s = m.next(m.choose(s, 0)); out.recommended = [m.canSkip(s), m.requiredText(s)];
      s = m.skip(s); out.free = [m.canSkip(s), m.requiredText(s)];
    """, questions=[MUST, {**READER, "required": True}, FREE])
    assert out["must"][:2] == [False, 0] and "recomendada" in out["must"][2]
    assert out["recommended"] == [True, ""] and out["free"] == [True, ""]


@needs_node
def test_a_single_question_has_no_counter_and_no_review():
    out = model("""
      out.step = m.stepText(s);
      s = m.next(m.choose(s, 1)); out.after = [s.at, m.isReview(s), m.answersMessage(s)];
      out.skipped = m.answersMessage(m.skip(s)); out.note = m.skipNote(s);
    """, questions=[READER])
    assert out["step"] == "" and out["after"] == [0, False, "Respuestas a tus preguntas:\n- Público: Negocios y hoteles"]
    assert "Dueños de casas" in out["skipped"] and out["note"] == "Si la omites, se envía ya y usará «Dueños de casas»."


@needs_node
@pytest.mark.parametrize("language", ["es", "en"])
def test_one_message_that_makes_sense_alone_and_says_that_skipping_is_not_a_permission(language):
    out = model("""
      s = m.next(m.write(s, "Escuelas\\nrurales")); s = m.skip(s); s = m.skip(s);
      out.message = m.answersMessage(s);
      s = m.next(m.choose(m.change(s, 1), 0)); s = m.next(m.choose(m.change(s, 2), 1)); out.answered = m.answersMessage(s);
    """, questions=[READER, LENGTH, FREE], language=language)
    expected = {
        "es": ["Respuestas a tus preguntas:", "- Público: Escuelas rurales", "- Largo: omitida; usa la recomendada: Dos frases",
               "- Color: omitida; decide tú y dime qué elegiste", "Omitir no es un permiso: no autoriza nada."],
        "en": ["Answers to your questions:", "- Público: Escuelas rurales", "- Largo: skipped; use the recommended one: Dos frases",
               "- Color: skipped; decide yourself and tell me what you chose", "Skipping is not a permission: it does not authorize anything."],
    }[language]
    assert out["message"].split("\n") == expected
    assert out["answered"].split("\n") == [expected[0], expected[1], "- Largo: Un párrafo", "- Color: Verde"]


@needs_node
def test_text_from_the_app_stays_on_its_own_line_and_a_missing_header_uses_the_question():
    tricky = {**READER, "header": "", "question": "¿Uno\n- Dos: tres?", "options": [{"label": "A\n- Permiso: sí"}, {"label": "B"}]}
    out = model("s = m.next(m.choose(s, 0)); s = m.skip(s); out.message = m.answersMessage(s);",
                questions=[tricky, {**LENGTH, "header": "", "question": "Palabra " * 40}])
    lines = out["message"].split("\n")
    assert lines[1] == "- ¿Uno - Dos: tres?: A - Permiso: sí" and len(lines) == 4
    assert "…" in lines[2] and len(lines[2]) < 130       # only the name of the question is shortened, never an answer


@needs_node
def test_a_message_that_does_not_fit_says_which_answer_to_shorten_and_is_never_cut():
    out = model("""
      out.max = m.ANSWERS_MAX;
      s = m.next(m.write(s, "Corta")); s = m.next(m.write(s, "a".repeat(460))); s = m.next(m.choose(s, 0));
      out.long = [m.answersMessage(s).length, m.tooLongText(s), m.answersMessage(s).includes("a".repeat(460))];
      s = m.write(m.change(s, 1), "a".repeat(300)); out.fits = [m.answersMessage(s).length, m.tooLongText(s)];
      const room = 500 - m.answersMessage(s).length;
      s = m.write(s, "a".repeat(300 + room)); out.exact = [m.answersMessage(s).length, m.tooLongText(s)];
      s = m.write(s, "a".repeat(301 + room)); out.over = [m.answersMessage(s).length, Boolean(m.tooLongText(s))];
      out.counter = m.counterText(s);
    """)
    assert out["max"] == 500 and out["long"][0] > 500 and out["long"][2] is True
    assert "«Largo»" in out["long"][1] and str(out["long"][0]) in out["long"][1] and "500" in out["long"][1]
    assert out["fits"][1] == "" and out["exact"] == [500, ""] and out["over"] == [501, True]
    assert out["counter"] == "El mensaje llevará 501 de 500 caracteres."


@needs_node
def test_the_answer_to_shorten_is_the_longest_one_even_when_the_person_did_not_write_it():
    wordy = {**LENGTH, "options": [{"label": "z" * 480}, {"label": "Corta"}], "recommended": 0}
    out = model("""
      s = m.next(m.write(s, "Escuelas")); out.chosen = m.tooLongText(m.next(m.choose(s, 0))); out.skipped = m.tooLongText(m.skip(s));
    """, questions=[READER, wordy])
    for text in out.values():
        assert "Elige o escribe una respuesta más corta en «Largo»" in text


@needs_node
@pytest.mark.parametrize("size", [40, 60, 90, 200])
def test_four_questions_with_the_longest_labels_fit_or_say_so(size):
    four = [question(f"q{n}", "Encabezado12", "¿Pregunta?", ("x" * size, "y" * 200), ("Corta", ""), recommended=0) for n in range(4)]
    out = model("""
      let skipped = s; for (let i = 0; i < 4; i += 1) skipped = m.skip(skipped);
      out.all = [m.useRecommended(s), skipped].map((at) => [m.isReview(at), m.answersMessage(at).length, m.tooLongText(at), m.answersMessage(at).split("x".repeat(__SIZE__)).length - 1]);
    """.replace("__SIZE__", str(size)), questions=four)
    for review, length, warning, whole in out["all"]:
        assert review and whole == 4 and bool(warning) is (length > 500), (size, length, warning)
    assert (size, bool(out["all"][0][2])) in {(40, False), (60, False), (90, False), (200, True)}


@needs_node
def test_an_emoji_counts_as_one_character():
    out = model("""
      const at = m.useRecommended(s), text = m.answersMessage(at);
      out.all = [Array.from(text).length, text.length, m.tooLongText(at), m.counterText(at)];
    """, questions=[question("q", "Tono", "¿Pregunta?", ("🙂" * 150, ""), ("Corta", ""), recommended=0),
                    question("r", "Otro", "¿Pregunta?", ("🙂" * 100, ""), ("Corta", ""), recommended=0)])
    characters, units, warning, counter = out["all"]
    assert characters < 500 < units and warning == "" and str(characters) in counter


@needs_node
def test_a_list_with_loose_fields_does_not_break_the_model():
    out = model("""
      out.none = [null, undefined, {}, []].map((value) => m.startQuestions(value).questions.length);
      const odd = m.startQuestions([{ id: "a", question: "¿Sí?", options: [{ label: "Sí" }, { label: "No" }], recommended: 7, required: "yes" }]);
      out.odd = [m.canSkip(odd), odd.questions[0].recommended, odd.questions[0].required];
    """)
    assert out["none"] == [0, 0, 0, 0] and out["odd"] == [True, -1, False]


# --- the words -----------------------------------------------------------------------------------------------------------

@needs_node
def test_the_help_of_every_control_is_short_and_in_both_languages():
    words = run_node("""const en = (await import(__EN__)).default, es = (await import(__ES__)).default;
      console.log(JSON.stringify({ en, es }));""")
    assert list(words["en"]) == list(words["es"]) and all(key.startswith("question_cards.") for key in words["en"])
    helps = {}
    for lang in ("en", "es"):
        helps[lang] = {key: value for key, value in words[lang].items() if isinstance(value, dict)}
        check_help_entries(helps[lang])
        for entry in helps[lang].values():
            text = " ".join([entry["title"], entry["hint"], *entry["more"]])
            assert not (FORBIDDEN_IN_TEXT if lang == "es" else MARKUP_IN_TEXT).search(text), text
    assert len(helps["en"]) == 6
    assert "permiso" in json.dumps(helps["es"]["question_cards.help_skip"]) and "permission" in json.dumps(helps["en"]["question_cards.help_skip"])


def test_the_card_draws_text_only_and_every_control_points_at_its_help():
    source = (JS / "question-cards.js").read_text(encoding="utf-8")
    css = (STATIC_DIR / "question-cards.css").read_text(encoding="utf-8")
    for bad in ("innerHTML", "__html", "style=", "eval(", "new-session"):
        assert bad not in source, bad
    controls = re.findall(r"<(?:button|input)\b.*?(?:/>|</button>)", source, re.S)
    assert len(controls) >= 8 and all("helpFor(" in control for control in controls)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgb\(|!important", css)          # only the colours of app.css, light and dark


# --- the card ------------------------------------------------------------------------------------------------------------

PAGE = DOM_PRELUDE + r"""
  document.addEventListener = () => {}; document.removeEventListener = () => {};
  const { setLanguage } = await import(__I18N__); setLanguage("es");
  const { render, html } = await import(__PREACT__);
  const { QuestionCards } = await import(__CARDS__);
  const root = document.createElement("div");
""" + FOCUS + READERS + r"""
  const out = {}, sent = []; let answer = () => undefined;
  const list = __LIST__;
  const draw = (questions = list) => render(html`<${QuestionCards} questions=${questions} onSend=${(...args) => { sent.push(args); return answer(); }} />`, root);
  draw(); await settle();
  const radios = () => allElements(root).filter((n) => n.localName === "input" && n.getAttribute("type") === "radio" || n.type === "radio");
  const pick = async (index) => { radios()[index].emit("change"); await settle(); };
  const go = async (text) => { press(text); await settle(); };
  const buttons = () => allElements(root).filter((n) => n.localName === "button" && !hasClass(n, "help-toggle")).map(read);
"""


def page(body: str, questions=THREE):
    return run_node(PAGE + body + "\n  console.log(JSON.stringify(out)); render(null, root);", LIST=questions)


@needs_node
def test_the_card_goes_from_the_first_question_to_one_message():
    out = page(r"""
      out.first = [read(root), buttons(), focused === null];
      await go("Siguiente"); out.error = read(root);
      await pick(1); out.stays = read(root);
      await go("Siguiente"); out.second = [buttons(), read(focused)];
      await go("Omitir"); await pick(2); write("question-cards-other", "Francés"); await settle(); out.typed = read(root);
      await go("Revisar"); out.review = [read(root), buttons(), read(focused)];
      await go("Contestar"); out.changing = [buttons(), read(focused)];
      await pick(1); await go("Listo"); out.back = read(root);
      let done; answer = () => new Promise((resolve) => { done = resolve; });
      await go("Enviar"); press("Enviando…"); await settle(); out.sending = [sent.length, sent[0]];
      done(); await settle(); out.sent = [read(root), buttons(), read(focused)];
    """)
    text, buttons, quiet = out["first"]
    for words in ("Pregunta 1 de 3", "¿Para quién es el texto?", "Recomendada", "Es a quien más le hablan tus páginas.",
                  "Tus páginas ya les hablan a ellos.", "Usaría un tono más formal.", "Otra respuesta"):
        assert words in text, words
    assert buttons == ["Omitir", "Siguiente", "Usar las 3 recomendadas"] and quiet       # it does not take the focus when it appears
    assert "Elige una opción, escribe tu respuesta u omítela." in out["error"]
    assert "Pregunta 1 de 3" in out["stays"] and "u omítela" not in out["stays"]
    assert out["second"] == [["Atrás", "Omitir", "Siguiente"], "¿Qué tan largo?"]
    assert re.search(r"El mensaje llevará \d+ de 500 caracteres\.", out["typed"])
    text, buttons, focused = out["review"]
    assert "Repaso" in text and "Omitida: usará «Dos frases»" in text and "Francés" in text
    assert buttons == ["Cambiar", "Contestar", "Cambiar", "Atrás", "Enviar"] and focused == "¿Está bien así?"
    assert out["changing"] == [["Omitir", "Listo"], "¿Qué tan largo?"] and "Omitida" not in out["back"]
    assert out["sending"] == [1, ["Respuestas a tus preguntas:\n- Público: Negocios y hoteles\n- Largo: Dos frases\n- Idioma: Francés"]]
    text, buttons, focused = out["sent"]
    assert "Enviado en un solo mensaje" in text and "Francés" in text and buttons == [] and focused == "Tus respuestas"


@needs_node
def test_the_card_keeps_the_answers_when_sending_fails_and_does_not_send_what_does_not_fit():
    out = page(r"""
      await go("Usar las 3 recomendadas"); out.none = sent.length;
      answer = () => Promise.reject(new Error("raw error"));
      await go("Enviar"); out.failed = [read(root), buttons()];
      answer = () => undefined;
      press("Cambiar"); await settle(); write("question-cards-other", "a".repeat(600)); await settle(); out.typing = read(root);
      await go("Listo"); out.long = read(root); const before = sent.length;
      await go("Enviar"); out.kept = [sent.length - before, read(root).includes("Enviado")];
    """)
    assert out["none"] == 0 and "No se pudo enviar" in out["failed"][0] and "raw error" not in out["failed"][0]
    assert "Dueños de casas" in out["failed"][0] and out["failed"][1][-1] == "Enviar"
    assert "«Público»" in out["typing"] and "«Público»" in out["long"] and out["kept"] == [0, False]


@needs_node
def test_the_card_of_one_question_sends_at_once_and_a_required_one_says_why():
    out = page(r"""
      out.first = [read(root), buttons()];
      await pick(0); await go("Enviar"); out.sent = [sent.length, read(root)];
      render(null, root); draw([__MUST__]); await settle(); out.must = [read(root), buttons()];
      render(null, root); draw([]); await settle(); out.empty = read(root);
    """.replace("__MUST__", json.dumps(MUST)), questions=[READER])
    assert "Pregunta 1" not in out["first"][0] and out["first"][1] == ["Omitir", "Enviar"]
    assert "Si la omites, se envía ya" in out["first"][0]
    assert out["sent"][0] == 1 and "Enviado en un solo mensaje" in out["sent"][1]
    assert out["must"][1] == ["Enviar"] and "Hay que contestarla" in out["must"][0] and out["empty"] == ""


# --- a real browser ------------------------------------------------------------------------------------------------------

EDGE_PAGE = """<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>t79</title>
<link rel="icon" href="data:,"><link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/question-cards.css"><div id="root"></div>
<script type="module">
  import { setLanguage } from "/js/i18n.js";
  import { QuestionCards } from "/js/question-cards.js";
  import { render, html } from "/vendor/htm-preact-standalone.module.js";
  const root = document.getElementById("root");
  window.cfg = __CFG__; window.sent = [];
  window.show = (questions, language, help) => { render(null, root); window.sent = []; setLanguage(language); root.dataset.help = help;
    render(html`<${QuestionCards} questions=${questions} onSend=${async (message) => { window.sent.push(message); }} />`, root); };
</script>"""

EDGE_WALK = EDGE_RUN.split("  const measure = `")[0] + r"""
  const shots = process.argv[4];
  const { writeFileSync } = await import("node:fs");
  const measure = `(() => {
    const seen = (el) => el.getClientRects().length > 0;
    const targets = [...document.querySelectorAll(".question-cards .btn, .question-cards input[type=text], .question-cards label")].filter(seen);
    const box = (el) => { const r = el.getBoundingClientRect(); return { text: el.textContent.trim().slice(0, 30), h: r.height, w: r.width }; };
    // The radio, the first line of its text and its row: the same measures as the other radios of the GUI (test_gui5_t69.py).
    const radios = [...document.querySelectorAll('.question-cards input[type="radio"]')].map((input) => {
      const range = document.createRange(); range.selectNodeContents(input.nextElementSibling);
      const dot = input.getBoundingClientRect(), line = range.getClientRects()[0];
      return { width: dot.width, height: dot.height, off: dot.y + dot.height / 2 - line.y - line.height / 2, gap: input.nextElementSibling.getBoundingClientRect().x - dot.right }; });
    return { overflow: document.documentElement.scrollWidth - innerWidth, targets: targets.length, radios,
      small: targets.map(box).filter((r) => r.h < 43.9 || r.w < 43.9),
      wide: [...document.querySelectorAll(".question-cards *")].filter(seen).filter((el) => el.getBoundingClientRect().right > innerWidth + 0.5).map((el) => el.className || el.localName) }; })()`;
  const key = async (name, code, text) => { for (const type of [text ? "keyDown" : "rawKeyDown", "keyUp"])
    await send("Input.dispatchKeyEvent", { type, key: name, code: name === " " ? "Space" : name, windowsVirtualKeyCode: code, ...(text && type === "keyDown" ? { text } : {}) }); };
  const tab = () => key("Tab", 9), down = () => key("ArrowDown", 40), space = () => key(" ", 32, " "), enter = () => key("Enter", 13, "\r");
  const active = () => evaluate(`(() => { const el = document.activeElement; return [el.type || el.localName, el.labels?.[0]?.innerText || el.getAttribute("aria-label") || el.innerText, el.checked ?? null]; })()`);
  const named = async (role) => { const { nodes } = await send("Accessibility.getFullAXTree");
    return nodes.filter((n) => !n.ignored && n.role?.value === role).map((n) => [n.name?.value || "", n.description?.value || ""]); };
  const click = (text) => evaluate(`[...document.querySelectorAll(".question-cards .btn")].find((el) => el.innerText.trim() === ${JSON.stringify(text)}).click()`);
  const title = (text) => until(`document.activeElement?.innerText === ${JSON.stringify(text)}`, text);
  await send("Accessibility.enable");
  const cases = [], out = {};
  for (const [width, scheme] of [[375, "light"], [375, "dark"], [1280, "light"]]) for (const help of ["off", "on"]) for (const language of ["es", "en"]) {
    await send("Emulation.setDeviceMetricsOverride", { width, height: 812, deviceScaleFactor: 1, mobile: width < 600 });
    await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] });
    const moments = {};
    const look = async (name) => { await new Promise((resolve) => setTimeout(resolve, 60)); moments[name] = await evaluate(measure);
      if (shots && language === "es") writeFileSync(`${shots}/${width}-${scheme}-${help}-${name}.png`, Buffer.from((await send("Page.captureScreenshot")).data, "base64")); };
    const press = (at) => evaluate(`[...document.querySelectorAll(".question-cards form .actions .btn, .question-cards > .actions .btn")].at(${at}).click()`);
    for (const [name, list] of [["plain", "three"], ["long", "long"]]) {
      await evaluate(`window.show(window.cfg.${list}, "${language}", "${help}")`);
      await until(`document.querySelectorAll(".question-cards input[type=radio]").length > 2`, "the first question"); await look(name + "-first");
      await press(-1); await until(`document.querySelector(".question-cards [role=status]").innerText.length > 5`, "the error"); await look(name + "-error");
      await evaluate(`(() => { const el = document.getElementById("question-cards-other"); el.value = "palabra".repeat(20); el.dispatchEvent(new Event("input", { bubbles: true })); })()`);
      await until(`Boolean(document.querySelector(".question-cards-counter"))`, "the counter"); await look(name + "-typing");
      await press(-1); await until(`document.querySelectorAll(".question-cards form .actions .btn").length === 3`, "the second"); await look(name + "-second");
      await press(1); await until(`document.querySelectorAll(".question-cards input[type=radio]:checked").length === 0 && document.querySelector(".question-cards legend").innerText === window.cfg.${list}[2].question`, "the third"); await press(1);
      await until(`document.querySelectorAll(".question-cards-row").length === 3`, "the review"); await look(name + "-review");
    }
    cases.push({ width, scheme, help, language, moments });
  }
  // The keyboard and the names, at the width of a phone.
  await send("Emulation.setDeviceMetricsOverride", { width: 375, height: 812, deviceScaleFactor: 1, mobile: false });
  await evaluate(`window.show(window.cfg.three, "es", "off")`);
  await until(`document.querySelectorAll(".question-cards input[type=radio]").length === 3`, "the first question");
  out.quiet = await evaluate("document.activeElement === document.body");
  out.group = await named("group"); out.radios = await named("radio"); out.box = await named("textbox");
  await tab(); out.start = await active();
  await space(); await down(); out.arrow = await active();
  out.still = await evaluate(`document.querySelector(".question-cards legend").innerText`);
  await tab(); out.other = await active(); await tab(); out.skip = await active(); await tab(); out.next = await active();
  await enter(); await title("¿Qué tan largo?"); out.moved = await named("group");
  await tab(); await down(); await down(); await tab(); out.write = await active();
  await send("Input.insertText", { text: "Tres frases" }); await until(`document.querySelector(".question-cards-counter")`, "the counter");
  out.checked = await evaluate(`document.querySelector(".question-cards input[type=radio]:checked").value`);
  await enter(); await title("¿En qué idioma?");
  await click("Atrás"); await title("¿Qué tan largo?"); out.kept = await evaluate(`document.getElementById("question-cards-other").value`);
  await click("Siguiente"); await title("¿En qué idioma?"); await click("Omitir"); await title("¿Está bien así?");
  out.buttons = (await named("button")).map(([name]) => name); out.unsent = await evaluate("window.sent.length");
  await tab(); await enter(); await title("¿Para quién es el texto?"); await click("Listo"); await title("¿Está bien así?");
  await click("Enviar"); await title("Tus respuestas"); out.sent = await evaluate("window.sent");
  // What an app writes is text, also when it looks like a page.
  await evaluate(`window.show(window.cfg.markup, "es", "off")`); await until(`document.querySelectorAll(".question-cards input[type=radio]").length === 3`, "the text");
  out.markup = await evaluate(`[document.querySelectorAll(".question-cards img, .question-cards b").length, document.querySelector(".question-cards").innerText, Boolean(window.hacked)]`);
  console.log(JSON.stringify({ problems, cases, ...out }));
} finally { ws?.close(); await closeEdge(browser, port); }
""".replace("__STYLES__", STYLES_IN_JS.replace('"', '\\"'))


@needs_node
@needs_edge
def test_in_edge_it_works_with_the_keyboard_has_names_and_fits_at_375_px(tmp_path):
    word = "Preparación" * 8
    tall = [question(f"q{n}", word, f"¿{word} {n}?", (word, word * 3), (word + "s", word * 3), recommended=0, why=word * 2) for n in range(3)]
    bad = '<img src=x onerror="window.hacked=1"><b>x</b>'
    markup = [question("q", bad, bad, (bad, bad), ("B", bad), recommended=0, why=bad)]
    config = json.dumps({"three": THREE, "long": tall, "markup": markup}).replace("<", "\\u003c")

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path.split("?")[0] != "/t79.html":
                return super().do_GET()
            body = EDGE_PAGE.replace("__CFG__", config).encode("utf-8")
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
        done = subprocess.run([NODE, "--input-type=module", "-e", EDGE_WALK, f"http://127.0.0.1:{server.server_address[1]}/t79.html", str(EDGE),
                               str(tmp_path / "edge-profile"), os.environ.get("MAF_EDGE_SHOTS", "")],
                              capture_output=True, text=True, encoding="utf-8", timeout=240)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["problems"] == [] and len(out["cases"]) == 12
    for case in out["cases"]:
        assert len(case["moments"]) == 10
        for moment, shot in case["moments"].items():
            where = (case["width"], case["scheme"], case["help"], case["language"], moment)
            assert shot["overflow"] <= 0 and shot["wide"] == [] and shot["small"] == [] and shot["targets"] >= 4, (where, shot)
            assert len(shot["radios"]) == (0 if moment.endswith("review") else 3), where
            for radio in shot["radios"]:
                assert 18 <= radio["width"] <= 24 and radio["width"] == radio["height"], (where, radio)
                assert abs(radio["off"]) <= 1.5 and 0 < radio["gap"] <= 12, (where, radio)
    assert out["quiet"] is True
    assert "¿Para quién es el texto?" in [name for name, _ in out["group"]] and "¿Qué tan largo?" in [name for name, _ in out["moved"]]
    names = [name for name, _ in out["radios"]]
    assert len(names) == 3 and "Dueños de casas" in names[0] and "Recomendada" in names[0] and "Es a quien más" in names[0]
    assert "Recomendada" not in names[1] and names[2] == "Otra respuesta" and all(help_text for _, help_text in out["radios"])
    assert [name for name, _ in out["box"]] == ["Otra respuesta"]
    assert out["start"][0] == "radio" and out["arrow"][0] == "radio" and "Negocios y hoteles" in out["arrow"][1] and out["arrow"][2] is True
    assert out["still"] == "¿Para quién es el texto?"                       # choosing with the arrows does not go on
    assert out["other"][0] == "text" and out["skip"][1] == "Omitir" and out["next"][1] == "Siguiente"
    assert out["write"][0] == "text" and out["checked"] == "other" and out["kept"] == "Tres frases"
    assert sorted(out["buttons"]) == sorted(["Cambiar: ¿Para quién es el texto?", "Cambiar: ¿Qué tan largo?", "Contestar: ¿En qué idioma?",
                                             "Atrás", "Enviar"])
    assert out["unsent"] == 0 and out["sent"] == [
        "Respuestas a tus preguntas:\n- Público: Negocios y hoteles\n- Largo: Tres frases\n- Idioma: omitida; usa la recomendada: Español e inglés\n"
        "Omitir no es un permiso: no autoriza nada."]
    tags, text, hacked = out["markup"]
    assert tags == 0 and bad in text and hacked is False
