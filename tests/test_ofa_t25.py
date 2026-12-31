# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T25: an app also writes the texts of the example office, whose fields have other names or no title.

The contract marks which field is the text. The server says it next to every result, and the page never guesses it."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field

from multiagent.contracts import HumanStepSubmission
from multiagent.contracts_data import load_contracts_file
from multiagent.documents import DOCUMENT_KEY
from multiagent.run_request import RunRequest
from multiagent.services import ApplicationServices
from multiagent.services.office_app_step import _FORMAT, _FORMAT_UNTITLED, _answer, text_fields
from test_ofa_t15 import approved, waiting, world  # noqa: F401 - shared app doubles
from test_ofa_t19a import SETUP, needs_node, run_node

OFFICES = Path(__file__).resolve().parents[1] / "examples" / "offices"
MENU, NOTICE, REPLY = ({"title": "title", "content": "menu"}, {"title": "title", "content": "body"},
                       {"title": None, "content": "reply"})
PLAIN = {"title": "title", "content": "content"}
MARK = {DOCUMENT_KEY: True}


# -- which results an app can write

@pytest.mark.parametrize("area,contract,fields", [
    ("cafe/areas/menu", "WeeklyMenu", MENU),
    ("cafe/areas/notices", "Notice", NOTICE),
    ("cafe/areas/notices", "Reply", REPLY),
    ("cafe/areas/purchasing", "OrderList", None),
    ("school/areas/notices", "Notice", NOTICE),
    ("school/areas/notices", "Reply", REPLY),
    ("school/areas/follow-up", "ProgressNote", {"title": None, "content": "note"}),     # its level keeps the apps out, not its shape
    ("school/areas/planning", "LessonPlan", None),
])
def test_the_contracts_of_the_example_offices(area, contract, fields):
    contracts, _ = load_contracts_file(OFFICES / area / "contracts.yaml")
    assert text_fields(contracts[contract].model_json_schema()) == fields


def test_no_example_contract_is_missing_here():
    found = [name for path in sorted(OFFICES.glob("*/areas/*/contracts.yaml")) for name in load_contracts_file(path)[0]]
    assert sorted(found) == ["LessonPlan", "Notice", "Notice", "OrderList", "ProgressNote", "Reply", "Reply", "WeeklyMenu"]


def schema(tmp_path: Path, **fields) -> dict:
    path = tmp_path / "contracts.yaml"
    path.write_text(json.dumps({"schema": "maf.contracts/1", "contracts": {"Made": {"fields": fields}}}), encoding="utf-8")
    return load_contracts_file(path)[0]["Made"].model_json_schema()


TEXT, DOCUMENT = {"type": "string"}, {"type": "string", "document": True}


@pytest.mark.parametrize("fields,expected", [
    ({"body": DOCUMENT}, {"title": None, "content": "body"}),
    ({"title": TEXT, "body": DOCUMENT}, NOTICE),                                          # no limit: 120 characters fit
    ({"title": {**TEXT, "max_length": 120}, "body": DOCUMENT}, NOTICE),
    ({"title": {**TEXT, "max_length": 119}, "body": DOCUMENT}, None),
    ({"title": {**TEXT, "required": False, "max_length": 120}, "body": DOCUMENT}, NOTICE),
    ({"title": {**TEXT, "required": False, "max_length": 119}, "body": DOCUMENT}, None),
    ({"title": TEXT, "body": {**DOCUMENT, "required": False}}, NOTICE),
    ({"title": DOCUMENT}, {"title": None, "content": "title"}),
    ({"title": {"type": "enum", "values": ["Open", "Closed"]}, "body": DOCUMENT}, None),
    ({"title": {"type": "integer"}, "body": DOCUMENT}, None),
    ({"heading": TEXT, "body": DOCUMENT}, None),                                          # only a field called title is one
    ({"title": TEXT, "body": DOCUMENT, "hashtags": TEXT}, None),
    ({"title": TEXT, "body": DOCUMENT, "hashtags": {**TEXT, "required": False}}, None),   # nobody would know it is empty
    ({"body": DOCUMENT, "tags": {"type": "list", "items": TEXT}}, None),
    ({"body": TEXT}, None), ({"title": TEXT, "body": TEXT}, None),                        # nobody marked it: it is not guessed
    ({"title": TEXT, "content": TEXT}, PLAIN),                                            # as it was
    ({"title": {**TEXT, "max_length": 40}, "content": DOCUMENT}, PLAIN),
    ({"title": TEXT, "content": TEXT, "hashtags": TEXT}, None),
])
def test_the_rule(tmp_path, fields, expected):
    assert text_fields(schema(tmp_path, **fields)) == expected


def test_the_rule_with_contracts_written_in_python():
    class Strict(BaseModel):
        model_config = ConfigDict(extra="forbid")

    class Two(Strict):
        body: str = Field(json_schema_extra=MARK)
        note: str = Field(json_schema_extra=MARK)

    class Rows(Strict):
        body: list[str] = Field(json_schema_extra=MARK)

    class Choice(Strict):
        body: Literal["yes"] = Field(json_schema_extra=MARK)

    class LongTitle(Strict):                 # no title of 120 characters is long enough for it
        title: str = Field(min_length=121)
        body: str = Field(json_schema_extra=MARK)

    for made in (Two, Rows, Choice, LongTitle):
        assert text_fields(made.model_json_schema()) is None
    for wrong in (None, [], {}, {"type": "array"}, {"type": "object"}, {"type": "object", "properties": {"body": True}},
                  {"type": "object", "properties": {"title": "x", "content": "y"}}):
        assert text_fields(wrong) is None


# -- what an app is told

def test_the_instructions_do_not_grow_and_say_when_there_is_no_title():
    assert len(_FORMAT_UNTITLED) <= len(_FORMAT) <= 1103
    asked = "Put only the document title in summary (at most 120 characters) and the complete text in decisions, in order: "
    assert asked in _FORMAT and "document title" not in _FORMAT_UNTITLED and "no title" in _FORMAT_UNTITLED
    before, after = _FORMAT.split(asked)
    assert _FORMAT_UNTITLED.startswith(before) and _FORMAT_UNTITLED.endswith(after)       # every other rule is the same


HELLO, OPEN = "Hello, Ana.", "We open at nine."


@pytest.mark.parametrize("summary,entries,text", [
    ("text", [HELLO, OPEN], f"{HELLO}\n\n{OPEN}"),
    ("'Text'.", [HELLO], HELLO),
    ("Reply to Ana", [HELLO], HELLO),                                                     # a title or a note that nobody asked for
    ("Reply to Ana", ["Reply to Ana", HELLO], f"Reply to Ana\n\n{HELLO}"),                # the text is never cut by guessing
    ("text", [".\n" + HELLO], ".\n" + HELLO),
    (f"text\n{HELLO}\n{OPEN}", [], f"{HELLO}\n{OPEN}"),
    (f"{HELLO}\n{OPEN}", [], f"{HELLO}\n{OPEN}"),
    (f"{HELLO}\n{OPEN}", [HELLO, OPEN], f"{HELLO}\n\n{OPEN}"),                            # nothing comes twice
    (f"Reply to Ana\n{HELLO}\n{OPEN}", [HELLO, OPEN], f"Reply to Ana\n\n{HELLO}\n\n{OPEN}"),   # only its first line is new
    (f"{HELLO}\n{OPEN}", [OPEN], f"{HELLO}\n\n{OPEN}"),
    (f"{HELLO}\n{OPEN}", ["Bye."], f"{HELLO}\n{OPEN}\n\nBye."),
    ("text\nThe hours are missing.", [HELLO], f"The hours are missing.\n\n{HELLO}"),
    ("Dear Ana, " * 20 + "\n" + OPEN, [], "Dear Ana, " * 20 + "\n" + OPEN),                 # longer than any title
])
def test_an_answer_without_a_title(summary, entries, text):
    assert _answer({"summary": summary, "decisions": entries}, titled=False) == ("", text)


@pytest.mark.parametrize("result,reason", [
    ({"summary": "text", "decisions": []}, "invalid_output"),
    ({"summary": "I wrote the reply.", "decisions": []}, "invalid_output"),
    ({"summary": f"text\n{HELLO}", "decisions": [], "verdict": "blocked"}, "invalid_output"),
    ({"summary": "answer_too_long", "decisions": []}, "answer_too_long"),
])
def test_an_answer_without_a_title_that_has_no_text(result, reason):
    assert _answer(result, titled=False) == reason


# -- the example offices, with doubles of the apps

@pytest.fixture
def examples(world):
    """The two example offices, installed as a person does, with the apps allowed in them."""
    offices = world.services.offices
    for name in ("cafe", "school"):
        offices.import_folder(OFFICES / name, actor="user:local")
        for area in offices.get(name)["areas"]:
            if world.services.offices.area_class(area["bundle"]) == "non_sensitive":
                asked = offices.request_cloud_permission(name, area["id"])
                world.services.user_approvals.decide(asked["approval_id"], "approve")
                offices.grant_cloud_permission(name, area["id"], approval_id=asked["approval_id"])
    return world


def support(world, bundle: str, workflow: str) -> dict:
    return world.client.get("/gui/api/app-step/support", headers=world.headers,
                            params={"bundle": bundle, "workflow_id": workflow}).json()


def test_menus_notices_and_replies_can_be_asked_to_an_app_and_lists_cannot(examples):
    answers = {(bundle, workflow): support(examples, bundle, workflow) for bundle, workflow in (
        ("cafe__menu", "weekly_menu"), ("cafe__notices", "write_notice"), ("cafe__notices", "reply_message"),
        ("school__notices", "write_notice"), ("school__notices", "reply_message"), ("cafe__purchasing", "order_list"),
        ("school__planning", "lesson_plan"), ("school__follow-up", "progress_note"))}
    reasons = {key: answer["reason"] for key, answer in answers.items()}
    assert [reasons.pop(key) for key in (("cafe__purchasing", "order_list"), ("school__planning", "lesson_plan"))] == [
        "step_not_supported"] * 2
    assert reasons.pop(("school__follow-up", "progress_note")) == "area_protected"
    assert len(reasons) == 5 and set(reasons.values()) == {""}, reasons
    assert all(answers[key]["supported"] for key in reasons)


def ask(world, bundle: str, workflow: str, **inputs) -> str:
    step = support(world, bundle, workflow)["step_id"]
    run = world.services.runs.create(RunRequest(workflow_id=workflow, project_name="Example", inputs=inputs,
                                                step_modes={step: "human_guided"}), bundle=bundle)
    turn(world, bundle)
    assert world.services.runs.get(run["id"])["waiting_reason"] == "execute_step"
    return run["id"]


def turn(world, bundle: str) -> None:
    assert world.services.runs._bundle_runtime(bundle).worker.process_once()


def seen(world, run_id: str) -> dict:
    return world.client.get(f"/gui/api/runs/{run_id}", headers=world.headers).json()


BODY = {"executor_id": "claude_cli", "model": "test-model"}
SHAPES = [
    ("cafe__menu", "weekly_menu", {"order": "Monday to Friday"}, MENU),
    ("cafe__notices", "write_notice", {"topic": "Hours"}, NOTICE),
    ("school__notices", "reply_message", {"message": "Are you open?"}, REPLY),
]


@pytest.mark.parametrize("bundle,workflow,inputs,fields", SHAPES, ids=["menu", "notice", "reply"])
def test_a_text_comes_and_goes_with_the_fields_of_its_contract(examples, monkeypatch, bundle, workflow, inputs, fields):
    world, services, checked = examples, examples.services, []
    original = services.runs.human_check
    monkeypatch.setattr(services.runs, "human_check", lambda run_id, raw: checked.append(json.loads(raw)) or original(run_id, raw))

    def expected(title: str, text: str) -> dict:
        return {**({fields["title"]: title} if fields["title"] else {}), fields["content"]: text}

    run_id = ask(world, bundle, workflow, **inputs)
    assert "text_fields" not in json.dumps(seen(world, run_id))                            # there is no result yet
    world.answer.update(summary="This week", decisions=["First line.", "Second line."])
    response, _ = approved(world, run_id, BODY)
    first = expected("This week", "First line.\n\nSecond line.")
    assert response.json()["reason"] == "" and checked == [first]
    (saved,) = response.json()["run"]["artifacts"]                                         # the answer to the click says it too
    assert saved["data"] == first and saved["text_fields"] == fields
    objective = world.calls[-1][0]["objective"]
    assert objective.endswith(_FORMAT if fields["title"] else _FORMAT_UNTITLED)

    # Another version: the one before goes to the app with its own fields.
    services.runs.request_changes(run_id, "Shorter, please.")
    turn(world, bundle)
    world.answer.update(summary="Shorter", decisions=["One line."])
    assert approved(world, run_id, BODY)[0].json()["reason"] == ""
    assert "PREVIOUS_DRAFT:" in world.blobs[-1] and json.dumps(first, ensure_ascii=False) in world.blobs[-1]
    both = [(item["data"], item["text_fields"]) for item in seen(world, run_id)["artifacts"]]
    assert both == [(first, fields), (expected("Shorter", "One line."), fields)]

    # The person goes back to the first one: the contract takes it as it was.
    services.runs.request_changes(run_id, "Add the date.")
    turn(world, bundle)
    used = world.client.post(f"/gui/api/runs/{run_id}/human-submit", headers=world.headers,
                             json={"raw_response": json.dumps(both[0][0]), "provider": "app:claude_cli", "model": "test-model"})
    assert used.status_code == 200, used.text
    assert (used.json()["artifacts"][-1]["data"], used.json()["artifacts"][-1]["text_fields"]) == (first, fields)

    # A step that is done says it as well, also after the program starts again.
    services.runs.approve(run_id)
    ended = seen(world, run_id)
    assert ended["status"] == "completed" and [item["text_fields"] for item in ended["artifacts"]] == [fields] * 3
    from multiagent.gui.runs import run_view

    again = ApplicationServices.create(services.settings, dry_run=True)
    try:
        assert [item["text_fields"] for item in run_view(again, again.runs.get(run_id))["artifacts"]] == [fields] * 3
    finally:
        again.bundle_scans.close()
        again.runs.close()


def test_a_text_that_its_contract_refuses_is_not_delivered(examples, monkeypatch):
    world = examples
    run_id = ask(world, "cafe__notices", "reply_message", message="Are you open?")
    monkeypatch.setattr(world.services.runs, "human_check", lambda *_: {"ok": False, "contract": "Reply", "problems": []})
    assert approved(world, run_id, BODY)[0].json()["reason"] == "invalid_output"
    assert seen(world, run_id)["artifacts"] == [] and seen(world, run_id)["waiting"]["reason"] == "execute_step"


def test_a_result_of_another_shape_says_no_text(examples):
    world = examples
    list_id = ask(world, "cafe__purchasing", "order_list", inventory="No milk")
    order = {"products": [{"product": "Milk", "quantity": "12"}], "summary": "Milk, 12."}
    world.services.runs.human_submit(list_id, HumanStepSubmission(raw_response=json.dumps(order), provider="human"))
    (saved,) = seen(world, list_id)["artifacts"]
    assert saved["data"] == order and "text_fields" not in saved


def test_a_title_and_a_text_stay_as_they_were(world):
    run_id = waiting(world)
    assert approved(world, run_id, BODY)[0].json()["reason"] == ""
    (saved,) = seen(world, run_id)["artifacts"]
    assert saved["data"] == {"title": "Fresh draft", "content": "A real answer from the app."} and saved["text_fields"] == PLAIN
    assert world.calls[-1][0]["objective"].endswith(_FORMAT)


def test_a_run_outside_an_office_says_nothing_new(world, monkeypatch):
    run_id = waiting(world)
    approved(world, run_id, BODY)
    monkeypatch.setattr(world.services.offices, "office_of", lambda bundle: None)
    (saved,) = seen(world, run_id)["artifacts"]
    assert "text_fields" not in saved


# -- the page

def said_by_the_server(setup: str) -> str:
    """The double of the server of OFA-T19A, saying of each result which fields are its title and its text."""
    for old, new in (
        ("data: dataOf(text) }))", "data: dataOf(text), ...(text.text_fields ? { text_fields: text.text_fields } : {}) }))"),
        ("s.texts[s.attempt - 1] = { ...data, provider: body.provider, model: body.model };",
         "s.texts[s.attempt - 1] = { data, text_fields: s.texts[0]?.text_fields, provider: body.provider, model: body.model };"),
    ):
        assert setup.count(old) == 1
        setup = setup.replace(old, new)
    return setup


def page(body: str, *, language: str = "es", server: dict) -> dict:
    config = {"language": language, "mode": "simple", "storage": {}, "server": server}
    return run_node(said_by_the_server(SETUP).replace("__CFG__", json.dumps(config)) + body)


APP = {"provider": "app:codex_cli", "model": "gpt-6-luna"}
WEEK = {"title": "Menú de la semana", "menu": "Lunes: sopa.\nMartes: lentejas."}
ANSWER = {"reply": "Hola, Ana.\n\nAbrimos a las nueve."}
UNNAMED = {"title": None, "body": "Hoy cerramos a las dos."}
DRAWN = [
    (WEEK, MENU, "Menú de la semana Lunes: sopa. Martes: lentejas.", "Menú de la semana\n\nLunes: sopa.\nMartes: lentejas."),
    (ANSWER, REPLY, "Hola, Ana. Abrimos a las nueve.", ANSWER["reply"]),
    (UNNAMED, NOTICE, "Hoy cerramos a las dos.", UNNAMED["body"]),                         # a title that the contract lets out
]


@needs_node
@pytest.mark.parametrize("data,fields,shown,copied", DRAWN, ids=["title", "no_title", "empty_title"])
def test_the_text_is_drawn_copied_and_used_whatever_its_fields_are_called(data, fields, shown, copied):
    text = {"data": data, "text_fields": fields, **APP}
    out = page(r"""
      await show(); await has("Usar este texto"); await settle(80); const card = byClass("office-step-text")[0];
      const drawn = { bubble: bubbles().at(-1), titles: byClass("office-step-title").length, parts: allElements(card).filter((n) => n.localName === "p").length, buttons: buttons() };
      press("Usar este texto"); await has("Copiar texto"); press("Copiar texto"); await has("Copiado"); done({ ...drawn, copied, posts: urls() });
    """, server={"reason": "review", "texts": [text], "app": {"state": "delivered", "executor_id": "codex_cli", "model": "gpt-6-luna", "attempt": 1}})
    assert out["bubble"] == "Redacción clara · Codex " + shown and out["copied"] == [copied]
    titled = bool(data.get("title"))
    assert out["titles"] == titled and out["parts"] == 1 + titled                           # no empty line where a title would be
    assert out["buttons"] == ["Usar este texto", "Pedir un cambio", "Descartar"] and out["posts"] == ["runs/run-1/approve"]


@needs_node
@pytest.mark.parametrize("data,fields,shown,copied", DRAWN, ids=["title", "no_title", "empty_title"])
def test_the_earlier_version_goes_back_with_its_own_fields(data, fields, shown, copied):
    text = {"data": data, "text_fields": fields, **APP}
    failed = {"state": "failed", "reason": "timeout", "executor_id": "codex_cli", "model": "gpt-6-luna", "attempt": 2,
              "started_at": "2026-12-28T17:00:00+00:00"}
    out = page(r"""
      await show(); await waitUntil(() => buttons().includes("Usar la versión anterior"), 4000, "the way out: " + read());
      press("Copiar texto"); await has("Copiado"); press("Usar la versión anterior");
      await waitUntil(() => server.reason === "review", 4000, "the review"); await has("Usar este texto"); await settle(80); done({ copied, posts: server.posts, bubble: bubbles().at(-1) });
    """, server={"attempt": 2, "texts": [text], "changes": ["Más corto"], "app": failed})
    assert [url for url, _ in out["posts"]] == ["runs/run-1/human-submit"] and out["copied"] == [copied]
    assert json.loads(out["posts"][0][1]["raw_response"]) == data
    assert out["bubble"] == "Redacción clara · Codex Versión 2 " + shown


@needs_node
def test_after_a_restart_an_ended_job_is_still_its_text():
    text = {"data": ANSWER, "text_fields": REPLY, **APP}
    out = page(r"""await show(); await has("Copiar texto"); await settle(80); done({ bubble: bubbles().at(-1), reads: server.reads.length });""",
               server={"status": "completed", "texts": [text]})
    assert out["bubble"] == "Redacción clara · Codex Hola, Ana. Abrimos a las nueve."


@needs_node
@pytest.mark.parametrize("data", [{**WEEK, "menu": "Lunes: sopa."}, {"reply": "Abrimos a las nueve."}], ids=["title", "no_title"])
def test_the_page_does_not_guess_which_field_is_the_text(data):
    out = page(r"""await show(); await has("Aprobar"); await has(__LAST__); done({ buttons: buttons(), office: byClass("office-step-text").length, text: read() });"""
               .replace("__LAST__", json.dumps(list(data.values())[-1])),
               server={"reason": "review", "texts": [{"data": data, **APP}], "app": {"state": "delivered", "executor_id": "codex_cli", "model": "gpt-6-luna", "attempt": 1}})
    assert {"Aprobar", "Pedir cambios", "Rechazar"} <= set(out["buttons"]) and out["office"] == 0
    assert "Usar este texto" not in out["buttons"] and "Copiar texto" not in out["buttons"]
    assert all(value in out["text"] for value in data.values())
