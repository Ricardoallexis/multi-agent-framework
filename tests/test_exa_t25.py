# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T25: repair small defects in app questions, avoid losing questions, and stop review rounds when the author asks."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from multiagent.executors.contract import ExecutorLaunchRequest
from multiagent.executors.questions import OFFICE_QUESTION_INSTRUCTION, QUESTION_INSTRUCTION, normalize_questions
from multiagent.tasks.envelopes import MAX_RESULT_BYTES, build_task_envelope, canonical_json, validate_task_result
from test_executor_services import RESULT, codex_out, copilot_out
from test_gui_executor_launch import EXECUTOR_IDS, GuiWorld
from test_orq_t71b import make_author, world  # noqa: F401
from test_orq_t72b import ask_rounds
from tests.test_gui5_t49 import texts
from tests.test_gui5_t79 import model, needs_node, page, question

OFFERS = {
    "es": re.compile(r"otra vez|otra revisión|Elige otra app|pedirl[ao]", re.I),
    "en": re.compile(r"\bagain\b(?! by itself)|another review|Choose another app", re.I),
}

VALID_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
CHAT_TASK = "gui-executor-" + "a" * 32
BASE_QUESTION = {
    "id": "format",
    "header": "Format",
    "question": "Should I use `json`?",
    "options": [
        {"label": "Short", "description": "A concise answer"},
        {"label": "Detailed", "description": "An expanded answer"},
    ],
    "recommended": 0,
    "why": "It fits the request.",
}


def _validate(result):
    return validate_task_result(result, task_id=CHAT_TASK, attempt=1, agent="executor:codex_cli")


@pytest.fixture
def adapters_world(tmp_path, monkeypatch):
    instance = GuiWorld(tmp_path, monkeypatch)
    instance.configure(EXECUTOR_IDS)
    yield instance
    instance.client.close()
    instance.services.runs.close()


def test_all_15_small_defects_are_repaired_within_bounds():
    variants = [
        # 1. Header > 30 chars (Spanish example from analysis)
        {**BASE_QUESTION, "id": "v1", "header": "Característica principal del pan"},
        # 2. Missing / empty / non-string header -> derived from question
        {"id": "v2", "question": "¿Qué característica principal prefieres en el pan artesanal?", "options": ["Blanco", "Integral"]},
        {**BASE_QUESTION, "id": "v3", "header": None, "question": "¿Tamaño?"},
        {**BASE_QUESTION, "id": "v4", "header": 123, "question": "   \n\t  ¿Cuál   prefieres?  "},
        # 3. Newlines / tabs / repeated spaces across every text field
        {
            "id": "v5",
            "header": "  Pan \n\t bueno ",
            "question": "¿Uno\r\no\tdos?",
            "options": [{"label": " A \n B ", "description": " C \t\n D "}, {"label": "E", "description": "F"}],
            "why": " Motivo \n en varias líneas ",
        },
        # 4. Question > 200 chars
        {**BASE_QUESTION, "id": "v6", "question": "¿" + ("x" * 205) + "?"},
        # 5. Why > 160 chars or non-string
        {**BASE_QUESTION, "id": "v7", "why": "m" * 161},
        {**BASE_QUESTION, "id": "v8", "why": ["not", "a", "string"]},
        # 6. Invalid ids (accents, spaces, leading symbol, > 64 chars, missing, symbols-only)
        {**BASE_QUESTION, "id": "pan-artesanal-último"},
        {**BASE_QUESTION, "id": "Mi Pregunta 1"},
        {**BASE_QUESTION, "id": "-malo"},
        {**BASE_QUESTION, "id": "z" * 70},
        {k: v for k, v in BASE_QUESTION.items() if k != "id"},
        {**BASE_QUESTION, "id": "???"},
        # 7. Plain-string options, > 4 options, bad option mixed with >= 2 valid ones (and remapped recommended)
        {**BASE_QUESTION, "id": "v15", "options": ["Blanco", "Integral", "Centeno", "Espelta", "Maíz"]},
        {**BASE_QUESTION, "id": "v16", "options": [None, {"label": "   "}, "Primero", "Segundo"], "recommended": 2},
        # 8. Option label > 60 chars, description > 160 chars, non-string description
        {
            **BASE_QUESTION,
            "id": "v17",
            "options": [
                {"label": "L" * 65, "description": "D" * 165},
                {"label": "Corto", "description": 999},
            ],
        },
        # 9. Invalid recommended / required values
        {**BASE_QUESTION, "id": "v18", "recommended": 9, "required": "yes"},
        {**BASE_QUESTION, "id": "v19", "recommended": True, "required": 1},
        {**BASE_QUESTION, "id": "v20", "recommended": -1, "required": True},
        # 10. HTML-like text stays literal text and within bounds
        {
            **BASE_QUESTION,
            "id": "v21",
            "header": "<b>Pan</b>",
            "question": '<img src=x onerror="hack()">¿Cuál?',
            "options": ["<b>A</b>", "<i>B</i>"],
        },
    ]

    # Check in batches of 4 so every single variant is tested end-to-end.
    for start in range(0, len(variants), 4):
        batch = variants[start:start + 4]
        kept = normalize_questions(batch)
        assert len(kept) == len(batch), (start, kept)
        validated = _validate({**RESULT, "questions": batch})
        assert len(validated["questions"]) == len(batch)
        assert len(canonical_json(validated)) <= MAX_RESULT_BYTES
        seen_ids = set()
        for item in validated["questions"]:
            assert VALID_ID.fullmatch(item["id"]) and item["id"] not in seen_ids
            seen_ids.add(item["id"])
            assert 1 <= len(item["header"]) <= 30 and "\n" not in item["header"] and "\r" not in item["header"]
            assert 1 <= len(item["question"]) <= 200 and "\n" not in item["question"] and "\r" not in item["question"]
            assert len(item["why"]) <= 160 and "\n" not in item["why"]
            assert 2 <= len(item["options"]) <= 4
            for opt in item["options"]:
                assert 1 <= len(opt["label"]) <= 60 and "\n" not in opt["label"]
                assert len(opt["description"]) <= 160 and "\n" not in opt["description"]
            if "recommended" in item:
                assert type(item["recommended"]) is int and 0 <= item["recommended"] < len(item["options"])
                assert item["required"] is False
            assert isinstance(item["required"], bool)

    # Specific check for derived header, truncation ellipsis, plain options, remapped recommended, and max 4 items.
    one_each = normalize_questions([variants[0], variants[1], variants[14], variants[15], variants[16]])
    assert len(one_each) == 4
    assert one_each[0]["header"] == "Característica principal del…" and len(one_each[0]["header"]) <= 30
    assert one_each[1]["header"].endswith("…") and len(one_each[1]["header"]) <= 30
    assert [opt["label"] for opt in one_each[2]["options"]] == ["Blanco", "Integral", "Centeno", "Espelta"]
    assert one_each[3]["options"] == [{"label": "Primero", "description": ""}, {"label": "Segundo", "description": ""}]
    assert one_each[3]["recommended"] == 0

    overlong = normalize_questions([variants[5], variants[6], variants[16]])
    assert len(overlong[0]["question"]) == 200 and overlong[0]["question"].endswith("…")
    assert len(overlong[1]["why"]) == 160 and overlong[1]["why"].endswith("…")
    assert len(overlong[2]["options"][0]["label"]) == 60 and overlong[2]["options"][0]["label"].endswith("…")
    assert len(overlong[2]["options"][0]["description"]) == 160 and overlong[2]["options"][0]["description"].endswith("…")
    assert overlong[2]["options"][1]["description"] == ""

    invalid_flags = normalize_questions([variants[17], variants[18], variants[19]])
    assert "recommended" not in invalid_flags[0] and invalid_flags[0]["required"] is False
    assert "recommended" not in invalid_flags[1] and invalid_flags[1]["required"] is False
    assert "recommended" not in invalid_flags[2] and invalid_flags[2]["required"] is True

    # Two questions missing id get distinct valid ids, and HTML stays literal text.
    missing_ids = normalize_questions([variants[12], {**variants[12]}, variants[20]])
    assert len({item["id"] for item in missing_ids}) == 3
    assert missing_ids[2]["question"] == '<img src=x onerror="hack()">¿Cuál?'


def test_questions_without_text_or_with_fewer_than_two_valid_options_are_discarded():
    bad = [
        None,
        "not a dict",
        {"id": "no-q", "header": "H", "options": ["A", "B"]},
        {"id": "empty-q", "header": "H", "question": "  \n\t ", "options": ["A", "B"]},
        {"id": "int-q", "header": "H", "question": 123, "options": ["A", "B"]},
        {"id": "no-opts", "question": "¿Cuál?"},
        {"id": "bad-opts", "question": "¿Cuál?", "options": "A, B"},
        {"id": "one-opt", "question": "¿Cuál?", "options": ["Solo una"]},
        {"id": "one-valid-opt", "question": "¿Cuál?", "options": ["Única", "", None, {"label": "  "}]},
    ]
    assert normalize_questions(bad) == []


def test_questions_none_of_which_could_be_read_stay_as_an_empty_list_and_no_questions_leave_no_field():
    absent = _validate(RESULT)
    assert "questions" not in absent

    for nothing in ([], None):                 # an app that fills every field although it asks nothing
        assert "questions" not in _validate({**RESULT, "questions": nothing})

    all_discarded = _validate({**RESULT, "questions": [{"question": "¿Cuál?", "options": ["Una"]}]})
    assert "questions" in all_discarded and all_discarded["questions"] == []

    malformed_type = _validate({**RESULT, "questions": "Which one?"})
    assert "questions" in malformed_type and malformed_type["questions"] == []


@pytest.mark.parametrize("executor_id", EXECUTOR_IDS)
def test_question_instruction_and_non_chat_prompt_parity(adapters_world, executor_id):
    adapter = dict(zip(EXECUTOR_IDS, adapters_world.adapters))[executor_id]

    def render(task_id: str) -> str:
        envelope = build_task_envelope(
            task_id=task_id, group_id="A", revision=1, attempt=1,
            assignee="executor:" + executor_id, status="running",
            objective="Summarize.", base_commit="", events_after=0,
        )
        return adapter.render_prompt(ExecutorLaunchRequest(
            task_id=task_id, task_envelope=envelope,
            workdir=Path(adapters_world.services.settings.local_dir), timeout_seconds=60,
        ))

    chat_prompt = render(CHAT_TASK)
    lower = chat_prompt.lower()
    assert QUESTION_INSTRUCTION in chat_prompt
    assert "If you cannot continue for any other reason, say why in the summary." in chat_prompt
    assert '"other"' in lower and "write another answer" in lower
    assert "language of the request" in lower
    assert "omit" in lower and "no questions" in lower
    assert "never ask for passwords" in lower
    # An office text also asks for what it left in brackets; a chat is told nothing about that.
    assert OFFICE_QUESTION_INSTRUCTION not in chat_prompt
    assert f"{QUESTION_INSTRUCTION} {OFFICE_QUESTION_INSTRUCTION}" in render("office-app-" + "a" * 32)

    for non_chat in ("ordinary-task", "gui-executor-123", f"{CHAT_TASK}-review-1", f"{CHAT_TASK}-analysis-1"):
        prompt = render(non_chat)
        assert QUESTION_INSTRUCTION not in prompt
        assert "optional result field questions" not in prompt.lower()
        assert "never ask for passwords" not in prompt.lower()
        if executor_id in ("antigravity_cli", "copilot_cli"):
            assert "Do not ask the user questions: if you cannot continue, say why in the summary." in prompt
        elif executor_id == "codex_cli":
            assert "answer questions, so do not ask any; if something is unclear, say so in your result." in prompt
        else:
            assert prompt.endswith("}\n")


@needs_node
def test_repeated_headers_use_the_question_text_in_answers_message_and_too_long_text():
    q1 = question("q1", "Pan", "¿Qué tipo de harina prefieres?", ("Blanca", ""), ("Integral", ""), recommended=0)
    q2 = question("q2", " pan ", "¿Qué tamaño de pieza quieres?", ("Chico", ""), ("Grande", ""), recommended=1)
    q3 = question("q3", "Entrega", "¿Para qué día?", ("Hoy", ""), ("Mañana", ""), recommended=0)
    long_q = "¿" + ("Pregunta muy larga sobre la presentación final del pedido " * 2).strip() + "?"
    q4 = question("q4", "Pan", long_q, ("Sí", ""), ("No", ""), recommended=0)

    out = model("""
      s = m.useRecommended(s);
      out.message = m.answersMessage(s);
      let sLong = m.startQuestions(list.slice(0, 3));
      sLong = m.next(m.write(sLong, "x".repeat(470)));
      sLong = m.next(m.choose(sLong, 0));
      sLong = m.next(m.choose(sLong, 0));
      out.tooLong = m.tooLongText(sLong);
    """, questions=[q1, q2, q3, q4], language="es")

    lines = out["message"].split("\n")
    assert lines[1] == "- ¿Qué tipo de harina prefieres?: Blanca"
    assert lines[2] == "- ¿Qué tamaño de pieza quieres?: Grande"
    assert lines[3] == "- Entrega: Hoy"
    assert lines[4].endswith(": Sí") and "…" in lines[4] and len(lines[4]) <= 66
    assert "«¿Qué tipo de harina prefieres?»" in out["tooLong"] and "«Pan»" not in out["tooLong"]

    # Also verify through the Preact card that repeated headers and HTML markup stay literal text.
    bad = '<img src=x onerror="window.hacked=1"><b>pan</b>'
    repaired = normalize_questions([
        {"header": "Pan", "question": f"¿Uno {bad}?", "options": ["A", "B"], "recommended": 0},
        {"header": "Pan", "question": "¿Dos?", "options": ["C", "D"], "recommended": 1},
    ])
    card_out = page(r"""
      out.tags = allElements(root).filter((node) => node.localName === "img" || node.localName === "b").length;
      out.text = read(root);
      await go("Usar las 2 recomendadas");
      await go("Enviar");
      out.sent = sent;
    """, questions=repaired)
    assert card_out["tags"] == 0 and bad in card_out["text"]
    assert card_out["sent"] == [[f"Respuestas a tus preguntas:\n- ¿Uno {bad}?: A\n- ¿Dos?: D"]]


@pytest.mark.parametrize("verdict", ["ready", "needs_changes", "blocked"])
def test_review_chain_stops_with_author_questions_and_launches_reviewer_once(world, monkeypatch, verdict):
    author = make_author(world)
    calls = []
    real = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        calls.append(task_id)
        if "-review-" in task_id:
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": "needs_changes"}))
        else:
            world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": verdict, "questions": [BASE_QUESTION]}))
        return real(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    response = ask_rounds(world, author, 2)
    assert response.status_code == 200, response.text
    chain = world.services.review_chain.status(author)
    assert chain["step"] == "waiting_person"
    assert chain["stop"] == "author_questions"
    assert chain["round"] == 1
    assert [task for task in calls if "-review-" in task] == [f"{author}-review-1"]
    assert not [task for task in calls if "-analysis-" in task]
    assert calls.count(author) == 1
    assert world.services.tasks.get_task(author)["state"] == "submitted"
    assert world.services.envelopes.get_result(author)["questions"][0]["id"] == "format"


@pytest.mark.parametrize("verdict, questions, expected_stop", [
    ("blocked", [], "author_blocked"),
    ("failed", [BASE_QUESTION], "author_failed"),
])
def test_review_chain_keeps_author_blocked_and_failed_when_appropriate(world, monkeypatch, verdict, questions, expected_stop):
    author = make_author(world)
    calls = []
    real = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        calls.append(task_id)
        if "-review-" in task_id:
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": "needs_changes"}))
        else:
            world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": verdict, "questions": questions}))
        return real(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    assert ask_rounds(world, author, 2).status_code == 200
    chain = world.services.review_chain.status(author)
    assert (chain["step"], chain["stop"]) == ("waiting_person", expected_stop)
    assert [task for task in calls if "-review-" in task] == [f"{author}-review-1"]


def test_author_questions_i18n_texts_exist_in_english_and_spanish():
    en, es = texts("en"), texts("es")
    key = "new_session.chain_stop.author_questions"
    assert key in en and key in es
    assert en[key] and es[key] and en[key] != es[key]
    assert re.findall(r"\{(\w+)\}", en[key]) == ["author"] and re.findall(r"\{(\w+)\}", es[key]) == ["author"]
    for lang, text in (("en", en[key]), ("es", es[key])):
        assert not re.search(r"\bchains?\b|\bcadenas?\b|executor|ejecutor|\bcupo|_|\b409\b", text, re.I), text
        assert not OFFERS[lang].search(text), text
        keys = list(texts(lang))
        assert keys[keys.index("new_session.chain_stop.author_failed") + 1] == key
