"""EXA-T24: optional, bounded questions in executor results."""
from __future__ import annotations

import json

import pytest

from multiagent.tasks.envelopes import (
    MAX_RESULT_BYTES, EnvelopeError, canonical_json, envelope_sha256, validate_task_result,
)
from test_executor_antigravity import good_run
from test_executor_services import RESULT, claude_out, codex_out, copilot_out
from test_gui_executor_launch import EXECUTOR_IDS, GuiWorld, launch_body, post_launch


QUESTION = {
    "id": "format", "header": "Format", "question": "Should I use `json`?",
    "options": [
        {"label": "Short", "description": "A concise answer"},
        {"label": "Detailed", "description": "An expanded answer"},
    ],
    "recommended": 0, "why": "It fits the request.", "required": True,
}


def _result(**changes):
    return {**RESULT, **changes}


def _validate(result):
    return validate_task_result(result, task_id="gui-executor-" + "a" * 32,
                                attempt=1, agent="executor:claude_cli")


def test_legacy_result_keeps_canonical_bytes_and_hash():
    before = _validate(_result())
    assert "questions" not in before
    assert _validate(before) == before
    assert envelope_sha256(_validate(before)) == envelope_sha256(before)
    assert canonical_json(_validate(before)) == canonical_json(before)


def test_questions_are_normalized_without_rejecting_the_result():
    bad_option = {**QUESTION, "id": "one-option", "options": QUESTION["options"][:1]}
    long_text = {**QUESTION, "id": "long", "question": "x" * 201}
    result = _validate(_result(questions=[
        QUESTION, bad_option, long_text, {**QUESTION, "id": "format"},
        {**QUESTION, "id": "third", "recommended": 9},
        {key: value for key, value in {**QUESTION, "id": "fourth"}.items() if key != "recommended"},
        {key: value for key, value in {**QUESTION, "id": "fifth"}.items()
         if key not in ("recommended", "required")},
        {**QUESTION, "id": "sixth"},
    ]))
    assert [item["id"] for item in result["questions"]] == ["format", "long", "format-2", "third"]
    assert result["questions"][0]["required"] is False
    assert result["questions"][1]["question"] == "x" * 199 + "…"
    assert result["questions"][3].get("recommended") is None
    assert result["questions"][3]["required"] is True
    assert result["summary"] == RESULT["summary"]


def test_an_optional_field_may_be_null_or_missing():
    plain = [{"label": "Short"}, {"label": "Detailed", "description": None}]
    kept = _validate(_result(questions=[
        {**QUESTION, "options": plain, "recommended": None, "why": None, "required": None},
        {"id": "bare", "header": "Format", "question": "Which one?", "options": plain},
        {**QUESTION, "id": "no-label", "options": [{"label": None}, {"label": "Detailed"}]},
    ]))["questions"]
    assert [item["id"] for item in kept] == ["format", "bare"]
    for item in kept:
        assert item["why"] == "" and item["required"] is False and "recommended" not in item
        assert [option["description"] for option in item["options"]] == ["", ""]


def test_question_lengths_and_total_result_size_are_bounded():
    valid = {**QUESTION, "header": "H" * 30, "question": "Q" * 200,
             "options": [{"label": "L" * 60, "description": "D" * 160}] * 2,
             "why": "W" * 160}
    assert len(_validate(_result(questions=[valid]))["questions"]) == 1
    for change, check in (
        ({"header": "H" * 31}, lambda item: item["header"] == "H" * 29 + "…"),
        ({"why": "W" * 161}, lambda item: item["why"] == "W" * 159 + "…"),
        ({"options": [{"label": "L" * 61, "description": "ok"}] * 2},
         lambda item: item["options"][0]["label"] == "L" * 59 + "…"),
    ):
        kept = _validate(_result(questions=[{**valid, **change}]))["questions"]
        assert len(kept) == 1 and check(kept[0])
    assert len(canonical_json(_validate(_result(questions=[valid])))) <= MAX_RESULT_BYTES


def test_questions_do_not_bypass_the_result_byte_limit():
    oversized = _result(summary="S" * 1500, decisions=["D" * 300] * 20,
                        contract_changes="C" * 1500, tests_not_run=["T" * 200] * 20,
                        risks=["R" * 300] * 16, questions=[QUESTION] * 4)
    with pytest.raises(EnvelopeError) as error:
        _validate(oversized)
    assert error.value.field == "result" and error.value.reason == "too_large"


@pytest.fixture
def world(tmp_path, monkeypatch):
    instance = GuiWorld(tmp_path, monkeypatch)
    instance.configure(EXECUTOR_IDS)
    yield instance
    instance.client.close()
    instance.services.runs.close()


@pytest.mark.parametrize("executor_id", EXECUTOR_IDS)
def test_each_adapter_delivers_questions_to_task_api(world, executor_id):
    answer = _result(questions=[QUESTION])
    if executor_id == "claude_cli":
        world.fake_cli.set("claude", stdout=claude_out(json.dumps(answer)))
    elif executor_id == "codex_cli":
        world.fake_cli.set("codex", stdout=codex_out(answer))
    elif executor_id == "copilot_cli":
        world.fake_cli.set("copilot", stdout=copilot_out(answer))
    else:
        from test_executor_antigravity import fenced
        world.fake_agy.set(run={"stdout": good_run(response=fenced(answer))})
    response = post_launch(world, launch_body(executor_id, **({"model": "model-x"} if executor_id == "copilot_cli" else {})))
    assert response.status_code == 200, response.text
    task_id = response.json()["task_id"]
    shown = world.client.get("/gui/api/tasks/" + task_id, headers=world.auth)
    assert shown.status_code == 200, shown.text
    assert shown.json()["result"]["questions"][0]["id"] == "format"
    assert shown.json()["result"]["questions"][0]["required"] is False


@pytest.mark.parametrize("executor_id", EXECUTOR_IDS)
def test_only_chat_tasks_receive_question_instructions(world, executor_id):
    adapter = dict(zip(EXECUTOR_IDS, world.adapters))[executor_id]
    from multiagent.executors.contract import ExecutorLaunchRequest
    from multiagent.tasks.envelopes import build_task_envelope
    from pathlib import Path
    def prompt(task_id):
        envelope = build_task_envelope(task_id=task_id, group_id="A", revision=1, attempt=1,
                                       assignee="executor:" + executor_id, status="running",
                                       objective="Summarize.", base_commit="", events_after=0)
        return adapter.render_prompt(ExecutorLaunchRequest(task_id=task_id, task_envelope=envelope,
                                                            workdir=Path(world.services.settings.local_dir),
                                                            timeout_seconds=60))
    assert "never ask for passwords" in prompt("gui-executor-" + "a" * 32).lower()
    assert "never ask for passwords" not in prompt("ordinary-task")


def test_a_question_with_a_secret_is_left_out_and_the_answer_stays(world):
    secret = "sk-FAKEsynthetic0123456789ABCDEFGH"
    question = {**QUESTION, "question": f"Use {secret}?"}
    world.fake_cli.set("claude", stdout=claude_out(json.dumps(_result(questions=[question, QUESTION]))))
    response = post_launch(world, launch_body("claude_cli"))
    assert response.status_code == 200, response.text
    task_id = response.json()["task_id"]
    assert response.json()["launch"]["outcome"] != "failed"
    shown = world.client.get("/gui/api/tasks/" + task_id, headers=world.auth)
    result = shown.json()["result"]
    assert shown.status_code == 200 and result["summary"] and [item["question"] for item in result["questions"]] == [QUESTION["question"]]
    assert secret not in json.dumps(result) and secret not in json.dumps(world.services.tasks.events(task_id=task_id))


@pytest.mark.parametrize("label, kept", [
    ("Presupuesto_2026_cocina_v3_final.xlsx", True), ("Contrato_arrendamiento_Lopez_2026_firmado.pdf", True),
    ("Screenshot_20261220-101532_WhatsApp.png", True), ("Factura_A00123_Proveedor_Luz_Dic2026.pdf", True),
    ("sk-FAKEsynthetic0123456789ABCDEFGH", False), ("sk-FAKEsynthetic0123456789ABCDEFGH.txt", False), ("aB3dE6gH9jK2mN5pQ8sT1vW4xY7zC0fG", False),
    ("aB3dE6gH9jK2mN5pQ8sT1vW4xY7zC0fG.pdf", False), ("Kx7-pQ2v_Zt9LmN4rB8wYc3HdJ6sFgTa1.png", False),
    ("PresupuestoCocinaReformaIntegral2026Final.xlsx", True),
])
def test_the_name_of_a_file_in_a_question_is_not_a_secret(label, kept):
    question = {**QUESTION, "options": [{"label": label, "description": ""}, {"label": "Otro", "description": ""}]}
    result = _validate(_result(questions=[question]))
    assert [item["options"][0]["label"] for item in result["questions"]] == ([label] if kept else [])
