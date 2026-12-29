# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T21: preserve app text and expose the state of an office app step."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from time import monotonic
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from launch_click_helpers import approve_click, click_request
from multiagent.api import create_app
from multiagent.gui.token import ensure_token
from multiagent.services.office_app_step import _answer
from multiagent.services.office_draft import OfficeDraftServices
from multiagent.executors.contract import RunStatus
from multiagent.tasks.envelopes import MAX_DECISION_CHARS
from test_executor_codex import fake, good_result, make_request, stream, workdir  # noqa: F401 - fake CLI
from test_executor_activations import FakeDetector
from test_executor_services import RESULT, claude_out, codex_out, make_world
from test_ofa_t15 import PROPOSAL, approved, post, waiting, world  # noqa: F401 - shared app doubles


def test_framework_continuation_is_rejoined():
    first = "A" * 180 + "."
    second = "B" * 180
    assert _answer({"summary": "Title", "decisions": [first, "(cont.) " + second]}) == (
        "Title", first + " " + second)


def test_long_title_preserves_document_text():
    title = "T" * 131
    assert _answer({"summary": title, "decisions": ["Complete text."]}) == (
        title[:120], "Complete text.")


def test_summary_fallback_only_for_a_document_and_nonfailure():
    result = {"summary": "Title\nComplete text.", "decisions": []}
    assert _answer(result) == ("Title", "Complete text.")
    assert _answer({"summary": "Title\n" + "x" * 350, "decisions": []}) == ("Title", "x" * 350)
    assert _answer({**result, "verdict": "blocked"}) == "invalid_output"
    assert _answer({"summary": "Title only", "decisions": []}) == "invalid_output"
    assert _answer({"summary": "Title\n", "decisions": []}) == "invalid_output"


def test_bad_continuation_is_invalid():
    assert _answer({"summary": "Title", "decisions": ["(cont.) Orphan"]}) == "invalid_output"


@pytest.mark.parametrize("executor_id", ["claude_cli", "codex_cli", "copilot_cli"])
def test_app_delivery_preserves_repaired_text_and_long_title(world, executor_id):
    run_id = waiting(world)
    title = "T" * 131
    first = "A" * 181 + "."
    second = "B" * 181
    world.answer.update(summary=title, decisions=[first, "(cont.) " + second])
    response, _ = approved(world, run_id, {"executor_id": executor_id, "model": "test-model"})
    assert response.json()["reason"] == ""
    assert response.json()["needs_info"] is False
    assert world.services.runs.get(run_id)["artifacts"][-1]["data"] == {
        "title": title[:120], "content": first + " " + second}


def test_blocked_answer_still_delivers_and_reports_need(world):
    run_id = waiting(world)
    world.answer.update(verdict="blocked", summary="Needed input", decisions=["Please provide [source file]."])
    response, _ = approved(world, run_id, {"executor_id": "claude_cli"})
    assert response.json()["reason"] == ""
    assert response.json()["needs_info"] is True
    status = world.client.get(f"/gui/api/runs/{run_id}/app-step", headers=world.headers)
    assert status.json()["state"] == "delivered"
    assert status.json()["needs_info"] is True


def test_status_tracks_work_failure_and_delivery_without_new_tasks(world, monkeypatch):
    run_id = waiting(world)
    url = f"/gui/api/runs/{run_id}/app-step"
    assert world.client.get(url, headers=world.headers).json()["state"] == "idle"
    world.answer["requests"] = [{"kind": "question"}]
    response, _ = approved(world, run_id, {"executor_id": "claude_cli", "model": "test-model"})
    assert response.json()["reason"] == ""
    delivered = world.client.get(url, headers=world.headers).json()
    assert delivered["state"] == "delivered" and delivered["needs_info"] is False
    assert delivered["step_id"] == "write_draft" and delivered["attempt"] == 1
    assert delivered["started_at"] and delivered["model"] == "test-model"
    calls = len(world.calls)
    world.client.get(url, headers=world.headers)
    assert len(world.calls) == calls
    world.services.runs.request_changes(run_id, "Change the ending.")
    assert world.services.runs._bundle_runtime("pilot-office__writing").worker.process_once()
    assert world.client.get(url, headers=world.headers).json()["state"] == "idle"


def test_cancel_stops_app_and_reports_run_changed(world, monkeypatch):
    run_id = waiting(world)
    started, release = Event(), Event()
    cancelled = []

    def blocked(task_id, executor_id, model, **kwargs):
        world.calls.append((world.services.tasks.get_task(task_id), executor_id, model, kwargs))
        started.set()
        assert release.wait(5)
        return {"outcome": "cancelled"}

    monkeypatch.setattr(world.services.executors, "run_task", blocked)
    def stop(task_id):
        cancelled.append(task_id)
        release.set()
        return True

    monkeypatch.setattr(world.services.executors.background, "cancel", stop)
    with ThreadPoolExecutor(max_workers=2) as pool:
        challenge = post(world, run_id, {"executor_id": "claude_cli"})
        approval_id = approve_click(world.services, click_request(challenge))
        future = pool.submit(post, world, run_id, {"executor_id": "claude_cli", "approval_id": approval_id})
        assert started.wait(5)
        working = world.client.get(f"/gui/api/runs/{run_id}/app-step", headers=world.headers).json()
        assert working["state"] == "working" and working["executor_id"] == "claude_cli"
        assert working["started_at"]
        cancel_started = monotonic()
        world.client.post(f"/gui/api/runs/{run_id}/cancel", headers=world.headers, json={})
        response = future.result(timeout=5)
        assert monotonic() - cancel_started < 5
    assert response.json()["reason"] == "run_changed"
    assert cancelled == [world.calls[0][0]["id"]]
    assert not world.services.runs.get(run_id)["artifacts"]
    status = world.client.get(f"/gui/api/runs/{run_id}/app-step", headers=world.headers).json()
    assert status["state"] == "failed" and status["reason"] == "run_changed"


def test_support_requires_an_installed_area_and_permission(world, monkeypatch):
    url = "/gui/api/app-step/support"
    response = world.client.get(url, headers=world.headers,
                                params={"bundle": "pilot-office__writing", "workflow_id": "draft"})
    assert response.json() == {"supported": True, "step_id": "write_draft", "reason": ""}
    monkeypatch.setattr(world.services.offices, "cloud_permission_for", lambda *args: False)
    response = world.client.get(url, headers=world.headers,
                                params={"bundle": "pilot-office__writing", "workflow_id": "draft"})
    assert response.json()["reason"] == "permission_required"
    for bundle in ("examples/offices/cafe", "examples/offices/school"):
        response = world.client.get(url, headers=world.headers,
                                    params={"bundle": bundle, "workflow_id": "draft"})
        assert response.json()["supported"] is False


def test_contract_and_area_length_precede_permission(world, monkeypatch):
    import multiagent.services.office_app_step as module

    run_id = waiting(world)
    monkeypatch.setattr(world.services.offices, "cloud_permission_for", lambda *args: False)
    original = world.services.runs.human_next
    monkeypatch.setattr(world.services.runs, "human_next", lambda identifier: {
        **original(identifier), "expected_schema": {"type": "object", "properties": {"other": {"type": "string"}}}})
    assert post(world, run_id, {"executor_id": "claude_cli"}).json()["reason"] == "step_not_supported"
    monkeypatch.setattr(world.services.runs, "human_next", original)
    monkeypatch.setattr(module, "OBJECTIVE_MAX", 1)
    assert post(world, run_id, {"executor_id": "claude_cli"}).json()["reason"] == "area_too_long"


@pytest.mark.parametrize("diagnostic", ["invalid_result_envelope", "no_result_envelope", "no result envelope"])
def test_missing_or_invalid_app_envelope_is_invalid_output(world, diagnostic):
    run_id = waiting(world)
    world.outcome.update(outcome="failed", notes=[diagnostic])
    response, _ = approved(world, run_id, {"executor_id": "claude_cli"})
    assert response.json()["reason"] == "invalid_output"
    status = world.client.get(f"/gui/api/runs/{run_id}/app-step", headers=world.headers).json()
    assert status["state"] == "failed" and status["reason"] == "invalid_output"


def test_limit_failure_is_visible_in_status(world):
    run_id = waiting(world)
    world.outcome.update(outcome="quota_exhausted")
    response, _ = approved(world, run_id, {"executor_id": "claude_cli"})
    assert response.json()["reason"] == "limit_reached"
    status = world.client.get(f"/gui/api/runs/{run_id}/app-step", headers=world.headers).json()
    assert status["state"] == "failed" and status["reason"] == "limit_reached"
    assert status["limit"] == response.json()["limit"]


def test_codex_repairs_only_an_overlong_result_item(fake, workdir):
    first = "A" * 180 + ". " + "B" * (MAX_DECISION_CHARS - 180)
    assert len(first) > MAX_DECISION_CHARS
    fake.scenario(stdout=stream(json.dumps(good_result(decisions=[first]))))
    result = fake.adapter.launch(make_request(workdir))
    assert result.status is RunStatus.COMPLETED
    assert result.result_envelope["decisions"] == [first]   # the service splits it and records the note


# -- what the review of the card found

BODY = {"executor_id": "claude_cli", "model": "sonnet"}


def step_status(world, run_id):
    return world.client.get(f"/gui/api/runs/{run_id}/app-step", headers=world.headers).json()


def test_a_long_first_line_is_not_a_title_so_no_text_is_lost():
    paragraph = "Dear families: " + "the trip leaves at half past eight from the main door, " * 5
    assert _answer({"summary": paragraph + "\n\nThe school", "decisions": []}) == "invalid_output"


def test_what_follows_the_title_in_the_summary_stays_in_the_text():
    opening = "Dear families: the trip leaves at half past eight from the main door, with water and a light lunch."
    title, content = _answer({"summary": "Letter to the families\n\n" + opening, "decisions": ["The school"]})
    assert (title, content) == ("Letter to the families", opening + "\n\nThe school")
    whole = ["Dear families:", "the trip leaves at eight."]
    assert _answer({"summary": "Letter\nDear families: the trip leaves at eight.", "decisions": whole}) == (
        "Letter", "Dear families:\n\nthe trip leaves at eight.")


def test_a_long_title_is_cut_between_two_words():
    title, _ = _answer({"summary": "Letter to the families " * 8, "decisions": ["Text."]})
    assert len(title) <= 120 and title.endswith(("Letter", "to", "the", "families"))


@pytest.mark.parametrize("summary", ["answer_too_long\nIt needs about 9000 letters.", "answer_too_long: it does not fit"])
def test_the_too_long_mark_may_bring_an_explanation(summary):
    assert _answer({"summary": summary, "decisions": []}) == "answer_too_long"


def test_an_answer_that_fills_every_entry_is_delivered():
    title, content = _answer({"summary": "Title", "decisions": ["x" * 300] * 20})
    assert title == "Title" and content.count("x") == 6000


def test_a_table_cut_between_entries_stays_one_table():
    rows = ["| Day | Work |\n| --- | --- |\n| Monday | Reading |", "| Tuesday | Art |"]
    assert _answer({"summary": "Title", "decisions": rows}) == ("Title", "\n".join(rows))


def test_the_format_says_how_an_app_reports_that_it_could_not():
    from multiagent.services.office_app_step import _FORMAT

    assert "set verdict to 'blocked' and put what is missing in decisions" in _FORMAT


def test_an_old_failure_is_not_shown_once_the_person_wrote_the_text(world):
    from multiagent.contracts import HumanStepSubmission

    run_id = waiting(world)
    world.outcome.update(outcome="timeout")
    response, _ = approved(world, run_id, BODY)
    assert response.json()["reason"] == "timeout" and step_status(world, run_id)["state"] == "failed"
    world.services.runs.human_submit(run_id, HumanStepSubmission(
        raw_response=json.dumps({"title": "Mine", "content": "By hand."}), provider="person", model=""))
    assert step_status(world, run_id)["state"] == "idle"


def test_an_area_without_review_still_says_what_was_delivered(world, monkeypatch):
    run_id = waiting(world)
    world.answer.update(verdict="blocked")
    approved(world, run_id, BODY)
    run = world.services.runs.get(run_id)
    ended = {**run, "status": "completed", "waiting_step": None, "waiting_attempt": None, "waiting_reason": None}
    monkeypatch.setattr(world.services.runs, "get", lambda identifier: ended)
    shown = step_status(world, run_id)
    assert shown["state"] == "delivered" and shown["needs_info"] is True


def test_nobody_keeps_seeing_work_that_ended_in_an_error(world, monkeypatch):
    run_id = waiting(world)
    challenge = click_request(post(world, run_id, BODY))
    approval_id = approve_click(world.services, challenge)
    original = world.services.tasks.transition

    def broken(*args, **kwargs):
        raise RuntimeError("disk")

    monkeypatch.setattr(world.services.tasks, "transition", broken)
    with pytest.raises(RuntimeError):
        post(world, run_id, {**BODY, "approval_id": approval_id})
    monkeypatch.setattr(world.services.tasks, "transition", original)
    assert step_status(world, run_id)["state"] == "failed"


def test_a_pending_scan_is_not_an_unsupported_area(world, monkeypatch):
    from multiagent.services.errors import ServiceError

    def pending(name):
        raise ServiceError("bundle_scan_pending", "Approve the scan", status=409, details={"approval_id": "a1"})

    monkeypatch.setattr(world.services.bundle_scans, "require_load", pending)
    response = world.client.get("/gui/api/app-step/support", headers=world.headers,
                                params={"bundle": "pilot-office__writing", "workflow_id": "draft"})
    assert response.status_code == 409 and "bundle_scan_pending" in response.text


def test_a_run_cancelled_before_the_task_exists_never_starts_the_app(world, monkeypatch):
    run_id = waiting(world)
    challenge = click_request(post(world, run_id, BODY))
    approval_id = approve_click(world.services, challenge)
    original = world.services.tasks.create_task

    def cancelled_meanwhile(*args, **kwargs):
        world.services.runs.cancel(run_id)
        world.services.office_app_step.cancel(run_id)
        return original(*args, **kwargs)

    monkeypatch.setattr(world.services.tasks, "create_task", cancelled_meanwhile)
    response = post(world, run_id, {**BODY, "approval_id": approval_id})
    assert response.json()["reason"] == "run_changed" and not world.calls
    assert step_status(world, run_id)["reason"] == "run_changed"


# -- with the real launch path and simulated programs

@pytest.fixture
def real(tmp_path):
    made = make_world(tmp_path, tmp_path / "bin")
    services = made.services
    services.settings.bundle_scan = "off"
    (Path(services.settings.executor_workdir_root) / ".git").mkdir(parents=True, exist_ok=True)
    services.offices.import_zip(OfficeDraftServices(services).package_bytes(PROPOSAL), actor="user:local")
    asked = services.offices.request_cloud_permission("pilot-office", "writing")
    services.user_approvals.decide(asked["approval_id"], "approve")
    services.offices.grant_cloud_permission("pilot-office", "writing", approval_id=asked["approval_id"])
    token = ensure_token(services.settings.gui_token_file)
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        yield SimpleNamespace(services=services, client=client, headers={"Authorization": f"Bearer {token}"},
                              programs=made.fake)
    services.executors.background.shutdown(3)
    services.bundle_scans.close()
    services.runs.close()


def test_cancelling_while_the_app_is_being_checked_never_starts_it(real):
    detector = FakeDetector()
    activations = real.services.executor_activations
    activations.detector = detector
    asked = activations.request("claude_cli")
    real.services.user_approvals.decide(asked["approval_id"], "approve")
    activations.activate("claude_cli", asked["approval_id"])
    checking, go_on = Event(), Event()
    real.programs.set("claude", stdout=claude_out(json.dumps({**RESULT, "summary": "Title", "decisions": ["Text."]})))
    run_id = waiting(real)
    approval_id = approve_click(real.services, click_request(post(real, run_id, BODY)))

    def slow(**kwargs):
        if step_status(real, run_id)["state"] == "working":
            checking.set()
            assert go_on.wait(10)
        return detector(**kwargs)

    activations.detector = slow
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(post, real, run_id, {**BODY, "approval_id": approval_id})
        assert checking.wait(15)
        assert real.services.executors.background.active() == []
        real.client.post(f"/gui/api/runs/{run_id}/cancel", headers=real.headers, json={})
        go_on.set()
        assert future.result(20).json()["reason"] == "run_changed"
    assert not real.programs.calls("claude")
    assert step_status(real, run_id)["reason"] == "run_changed"


def test_codex_without_a_final_message_gave_no_valid_answer(real):
    run_id = waiting(real)
    real.programs.set("codex", stdout=stream(None))
    response, _ = approved(real, run_id, {"executor_id": "codex_cli", "model": "gpt-5-mini"})
    assert response.json()["reason"] == "invalid_output"


def test_codex_split_is_recorded_like_in_the_other_apps(real):
    run_id = waiting(real)
    entry = "A" * 170 + ". " + "B" * 192
    real.programs.set("codex", stdout=codex_out({**RESULT, "summary": "Title", "decisions": [entry], "tests_not_run": []}))
    seen, original = [], real.services.executors.run_task

    def run_task(*args, **kwargs):
        seen.append(original(*args, **kwargs))
        return seen[-1]

    real.services.executors.run_task = run_task
    response, _ = approved(real, run_id, {"executor_id": "codex_cli", "model": "gpt-5-mini"})
    assert response.json()["reason"] == ""
    assert real.services.runs.get(run_id)["artifacts"][-1]["data"]["content"] == entry
    assert "decisions[0] split in two by the framework, wording unchanged" in " ".join(seen[0]["notes"])
