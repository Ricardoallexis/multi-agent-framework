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


# -- a refusal before the app starts, little quota and the folder of the program

SUPPORT = "/gui/api/app-step/support"


def refusing(world, monkeypatch, case):
    """Makes the next request of an app be refused before it starts; gives the text of the request and what is remembered beside the reason."""
    import multiagent.services.office_app_step as module
    from multiagent.services.errors import ServiceError

    executors, offices = world.services.executors, world.services.offices
    if case == "permission_required":
        monkeypatch.setattr(offices, "cloud_permission_for", lambda *args: False)
    elif case == "area_protected":
        monkeypatch.setattr(offices, "area_class", lambda bundle: "sensitive")
    elif case == "request_too_long":
        monkeypatch.setattr(module, "CONTEXT_MAX", 10)
    elif case == "app_folder_configured":
        monkeypatch.setattr(executors, "_executor", lambda executor_id: (object(), object(), {"workdir": "D:/work"}))
    elif case == "app_needs_git":
        (Path(world.services.settings.executor_workdir_root) / ".git").rmdir()
    elif case in ("app_unavailable", "limit_reached"):
        details = ({"reason": "executor_paused", "until": "2030-01-02T03:04:00+00:00"} if case == "limit_reached"
                   else {"reason": "executor_disabled"})

        def refuse(*args):
            raise ServiceError("invalid_state", "no", status=409, details=details)

        monkeypatch.setattr(executors, "_check_model", refuse)


REFUSED = ["area_protected", "permission_required", "request_too_long", "secret_in_text", "app_unavailable", "limit_reached",
           "app_folder_configured", "app_needs_git"]


@pytest.mark.parametrize("case", REFUSED)
def test_a_refusal_before_the_app_starts_is_remembered_like_any_failure(world, monkeypatch, case):
    run_id = waiting(world, request="Use sk-test123456789012345678901234567890" if case == "secret_in_text" else "Please write this.")
    refusing(world, monkeypatch, case)
    answer = post(world, run_id, {"executor_id": "codex_cli", "model": "test-model"}).json()
    assert answer["reason"] == case and not world.calls
    status = step_status(world, run_id)
    assert (status["state"], status["reason"], status["executor_id"], status["model"], status["step_id"], status["attempt"]) == (
        "failed", case, "codex_cli", "test-model", "write_draft", 1)
    assert status["started_at"] and status["needs_info"] is False
    assert status.get("limit") == answer.get("limit") and bool(answer.get("limit")) is (case == "limit_reached")


def test_the_next_refusal_brings_nothing_of_the_one_before(world, monkeypatch):
    run_id = waiting(world)
    with monkeypatch.context() as first:
        refusing(world, first, "limit_reached")
        post(world, run_id, {"executor_id": "claude_cli"})
    assert step_status(world, run_id)["limit"]
    refusing(world, monkeypatch, "app_needs_git")
    post(world, run_id, {"executor_id": "codex_cli"})
    status = step_status(world, run_id)
    assert (status["reason"], status["executor_id"]) == ("app_needs_git", "codex_cli") and "limit" not in status


def test_asking_for_the_click_is_no_failure(world):
    run_id = waiting(world)
    assert post(world, run_id, BODY).status_code == 409
    assert step_status(world, run_id)["state"] == "idle"


def test_a_refusal_never_covers_the_app_that_works(world, monkeypatch):
    run_id = waiting(world)
    started, release = Event(), Event()

    def blocked(task_id, executor_id, model, **kwargs):
        started.set()
        assert release.wait(10)
        return {"outcome": "submitted"}

    monkeypatch.setattr(world.services.executors, "run_task", blocked)
    approval_id = approve_click(world.services, click_request(post(world, run_id, BODY)))
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(post, world, run_id, {**BODY, "approval_id": approval_id})
        assert started.wait(10)
        assert post(world, run_id, BODY).json()["reason"] == "app_running"
        with monkeypatch.context() as other:
            refusing(world, other, "permission_required")
            assert post(world, run_id, {"executor_id": "codex_cli"}).json()["reason"] == "permission_required"
        status = step_status(world, run_id)
        release.set()
        assert future.result(10).json()["reason"] == ""
    assert status["state"] == "working" and status["executor_id"] == "claude_cli" and status["reason"] == ""


def test_an_earlier_version_goes_back_to_the_review_signed_by_the_app_that_wrote_it(world):
    run_id = waiting(world)
    approved(world, run_id, {"executor_id": "codex_cli", "model": "test-model"})
    first = world.services.runs.get(run_id)["artifacts"][-1]["data"]
    world.services.runs.request_changes(run_id, "Shorter")
    assert world.services.runs._bundle_runtime("pilot-office__writing").worker.process_once()
    response = world.client.post(f"/gui/api/runs/{run_id}/human-submit", headers=world.headers, json={
        "raw_response": json.dumps(first), "provider": "app:codex_cli", "model": "test-model", "notes": "Version 1, chosen again"})
    assert response.status_code == 200, response.text
    run = world.services.runs.get(run_id)
    assert (run["waiting_reason"], run["waiting_attempt"]) == ("review", 2) and run["artifacts"][-1]["data"] == first
    entries = world.client.get(f"/gui/api/threads/runs/{run_id}?after=0", headers=world.headers).json()["entries"]
    last = [entry for entry in entries if entry["kind"] == "step"][-1]
    assert (last["attempt"], last["executor"]["provider"], last["executor"]["model"]) == (2, "app:codex_cli", "test-model")
    assert step_status(world, run_id)["state"] == "idle"                   # no app is said to have worked in this attempt
    # The checks of what a person sends stay.
    world.services.runs.request_changes(run_id, "Again")
    assert world.services.runs._bundle_runtime("pilot-office__writing").worker.process_once()
    broken = world.client.post(f"/gui/api/runs/{run_id}/human-submit", headers=world.headers, json={
        "raw_response": json.dumps({"title": "Only this"}), "provider": "app:codex_cli"})
    assert broken.status_code in (400, 409, 422) and world.services.runs.get(run_id)["waiting_reason"] == "execute_step"


@pytest.mark.parametrize("outcome,floor", [
    ({"outcome": "refused", "notes": ["launch_refused: quota_below_launch_floor"], "reason": "quota_below_launch_floor"}, "quota_below_launch_floor"),
    ({"outcome": "failed", "notes": ["launch_refused: quota_below_launch_floor"]}, "quota_below_launch_floor"),
    ({"outcome": "quota_exhausted", "notes": ["not_started: quota under the pause floor", "failure:quota"]}, "quota_below_pause_floor"),
])
def test_little_quota_is_not_a_limit_nor_an_app_that_could_not(world, outcome, floor):
    run_id = waiting(world)
    world.outcome.clear()
    world.outcome.update(outcome)
    response, _ = approved(world, run_id, {"executor_id": "antigravity_cli"})
    assert response.json()["reason"] == "low_quota" and response.json()["limit"]["reason"] == floor
    status = step_status(world, run_id)
    assert (status["state"], status["reason"], status["limit"]) == ("failed", "low_quota", response.json()["limit"])


def test_a_spent_quota_is_still_a_limit(world):
    run_id = waiting(world)
    world.outcome.clear()
    world.outcome.update(outcome="quota_exhausted", notes=["not_started: plan limit reached", "failure:quota"])
    assert approved(world, run_id, {"executor_id": "antigravity_cli"})[0].json()["reason"] == "limit_reached"


def test_accepting_little_quota_goes_to_the_app_only_with_its_own_click(world):
    run_id = waiting(world)
    body = {"executor_id": "antigravity_cli"}
    plain = approve_click(world.services, click_request(post(world, run_id, body)))
    refused = post(world, run_id, {**body, "accept_quota_warning": True, "approval_id": plain})
    assert refused.status_code == 409 and not world.calls                  # a click that did not accept it is not worth more
    assert post(world, run_id, {**body, "accept_quota_warning": "yes"}).status_code == 422
    response, _ = approved(world, run_id, {**body, "accept_quota_warning": True})
    assert response.json()["reason"] == "" and world.calls[-1][3]["accept_quota_warning"] is True


def test_without_accepting_it_the_app_is_never_told_so(world):
    run_id = waiting(world)
    assert approved(world, run_id, {"executor_id": "antigravity_cli"})[0].json()["reason"] == ""
    assert not world.calls[-1][3].get("accept_quota_warning")


def test_support_says_the_reasons_of_the_folder_for_the_chosen_app(world, monkeypatch):
    params = {"bundle": "pilot-office__writing", "workflow_id": "draft"}

    def support(executor_id=None):
        return world.client.get(SUPPORT, headers=world.headers,
                                params={**params, **({"executor_id": executor_id} if executor_id else {})}).json()

    monkeypatch.setattr(world.services.executors, "_executor", lambda *args, **kwargs: pytest.fail("it measures nothing"))
    monkeypatch.setattr(world.services.executors, "_check_model", lambda *args, **kwargs: pytest.fail("it measures nothing"))
    assert support("codex_cli")["supported"] is True
    (Path(world.services.settings.executor_workdir_root) / ".git").rmdir()
    assert support("codex_cli") == {"supported": False, "step_id": "write_draft", "reason": "app_needs_git"}
    assert support("claude_cli")["supported"] is True and support()["supported"] is True
    monkeypatch.setitem(world.services.executors.registry.config.setdefault("executors", {}), "claude_cli", {"workdir": "D:/work"})
    assert support("claude_cli")["reason"] == "app_folder_configured" and support()["supported"] is True
    # Nobody gives a permission for an app that could never do it; what the area itself forbids comes first.
    monkeypatch.setattr(world.services.offices, "cloud_permission_for", lambda *args: False)
    assert support("codex_cli")["reason"] == "app_needs_git" and support("copilot_cli")["reason"] == "permission_required"
    monkeypatch.setattr(world.services.offices, "area_class", lambda bundle: "sensitive")
    assert support("codex_cli")["reason"] == "area_protected"


def test_the_text_of_an_app_never_falls_on_a_later_attempt_when_the_person_answered_first(world, monkeypatch):
    """ORQ-T83: the person answers by hand and asks for a change after the last look of the app's step at the run."""
    from multiagent.contracts import HumanStepSubmission

    run_id = waiting(world)
    submit = world.services.runs.human_submit

    def after_the_person(identifier, submission, **named):
        monkeypatch.setattr(world.services.runs, "human_submit", submit)
        submit(identifier, HumanStepSubmission(
            raw_response=json.dumps({"title": "By hand", "content": "Written by the person."}), provider="human"))
        world.services.runs.request_changes(identifier, "Change the ending.")
        assert world.services.runs._bundle_runtime("pilot-office__writing").worker.process_once()
        return submit(identifier, submission, **named)

    monkeypatch.setattr(world.services.runs, "human_submit", after_the_person)
    response, _ = approved(world, run_id, {"executor_id": "claude_cli", "model": "test-model"})
    assert response.status_code == 200 and response.json()["reason"] == "run_changed"
    run = world.services.runs.get(run_id)
    assert (run["status"], run["waiting_reason"], run["waiting_attempt"]) == ("waiting_human", "execute_step", 2)
    assert [item["data"]["title"] for item in run["artifacts"]] == ["By hand"]
    assert step_status(world, run_id)["state"] == "idle"      # the new attempt is free: nothing failed in it
