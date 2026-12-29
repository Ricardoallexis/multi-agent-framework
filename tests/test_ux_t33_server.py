# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T33A: one effort selection reaches each office app launch."""
from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest

from launch_click_helpers import approve_click, click_request
from multiagent.executors.effort_levels import fit_level
from multiagent.gui.launch_click import _digest
from multiagent.services.app_draft import AppDraftServices, timeout_for
from test_ofa_t12 import approved as draft_approved, post as draft_post, world as draft_world  # noqa: F401
from test_ofa_t15 import approved as step_approved, post as step_post, waiting, world as step_world  # noqa: F401


@pytest.mark.parametrize("levels,wanted,expected", [
    (("low", "medium", "high"), "medium", "medium"),
    (("low", "medium", "high"), "max", "high"),
    (("low", "high"), "medium", "low"),
    (("medium", "high"), "low", "medium"),
    ((), "high", None),
    (("custom",), "high", None),
    (("low", "high"), "custom", None),
    (("low",), None, None),
])
def test_fit_level(levels, wanted, expected):
    assert fit_level(levels, wanted) == expected


@pytest.mark.parametrize("level,multiplier", [(None, 1), ("high", 1), ("xhigh", 2), ("max", 3), ("ultra", 3)])
def test_heavy_levels_get_longer_time(level, multiplier):
    assert timeout_for(level, 180) == 180 * multiplier


def _efforts(world, monkeypatch, levels=("low", "medium", "high")):
    monkeypatch.setattr(world.services.executors, "_effort_view", lambda *_args: SimpleNamespace(levels=levels))


def test_draft_sends_fitted_level_in_click_and_task(draft_world, monkeypatch):
    _efforts(draft_world, monkeypatch)
    body = {"text": "A research office", "executor_id": "claude_cli", "model": "test-model", "effort": "max"}
    challenge = draft_post(draft_world, body)
    assert click_request(challenge)["sha256"] == _digest("office_draft", "", {
        "executor_id": "claude_cli", "model": "test-model", "sha256":
        hashlib.sha256(json.dumps([body["text"], "", ""],
        ensure_ascii=False, separators=(",", ":")).encode()).hexdigest(), "effort": "high"})
    response, _ = draft_approved(draft_world, body)
    assert response.status_code == 200 and response.json()["effort"] == "high"
    assert draft_world.captured["runs"][-1][3]["effort"] == "high"


def test_draft_without_effort_keeps_old_fields_and_task(draft_world, monkeypatch):
    _efforts(draft_world, monkeypatch)
    body = {"text": "A research office", "executor_id": "claude_cli", "model": "test-model"}
    response, _ = draft_approved(draft_world, body)
    assert response.status_code == 200 and "effort" not in response.json()
    assert "effort" not in draft_world.captured["runs"][-1][3]


def test_step_sends_fitted_level_and_status_keeps_it(step_world, monkeypatch):
    _efforts(step_world, monkeypatch)
    run_id = waiting(step_world)
    body = {"executor_id": "claude_cli", "model": "test-model", "effort": "ultra"}
    challenge = click_request(step_post(step_world, run_id, body))
    plain_challenge = click_request(step_post(step_world, run_id, {**body, "effort": None}))
    assert challenge is not None and plain_challenge is not None
    assert challenge["sha256"] != plain_challenge["sha256"]
    response, _ = step_approved(step_world, run_id, body)
    assert response.status_code == 200 and response.json()["effort"] == "high"
    assert step_world.calls[-1][3]["effort"] == "high"
    assert step_world.client.get(f"/gui/api/runs/{run_id}/app-step", headers=step_world.headers).json()["effort"] == "high"


def test_review_sends_fitted_level_and_no_level_keeps_old_task(draft_world, monkeypatch):
    _efforts(draft_world, monkeypatch)
    previous = {"name": "Office", "description": "Description", "areas": [
        {"name": "Research", "purpose": "Finds facts", "asks": "What?", "delivers": "A report",
         "rules": [], "sensitive": False}]}
    monkeypatch.setattr(draft_world.services.envelopes, "get_result", lambda task_id: {
        "summary": "Review", "decisions": [], "risks": ["A1 | Check the facts."]})
    body = {"text": "Review this", "draft": previous, "executor_id": "claude_cli", "model": "test-model", "effort": "max"}
    url = "/gui/api/offices/draft/review"
    challenge = draft_world.client.post(url, headers=draft_world.headers, json=body)
    assert click_request(challenge) is not None
    approval_id = approve_click(draft_world.services, click_request(challenge))
    response = draft_world.client.post(url, headers=draft_world.headers, json={**body, "approval_id": approval_id})
    assert response.status_code == 200 and response.json()["effort"] == "high"
    assert draft_world.captured["runs"][-1][3]["effort"] == "high"
    plain = {**body, "effort": None}
    plain_challenge = draft_world.client.post(url, headers=draft_world.headers, json=plain)
    assert click_request(plain_challenge)["sha256"] != click_request(challenge)["sha256"]
    plain_id = approve_click(draft_world.services, click_request(plain_challenge))
    plain_response = draft_world.client.post(url, headers=draft_world.headers, json={**plain, "approval_id": plain_id})
    assert plain_response.status_code == 200 and "effort" not in plain_response.json()
    assert "effort" not in draft_world.captured["runs"][-1][3]


def test_live_codex_model_levels_limit_the_fitted_level(draft_world, monkeypatch):
    _efforts(draft_world, monkeypatch, ("low", "medium", "high", "xhigh", "max", "ultra"))
    gone: list[str] = []
    monkeypatch.setattr(draft_world.services.executors, "_model_view", lambda *_args: SimpleNamespace(refused=tuple(gone)))
    draft_world.services.usage.codex_models = {"gpt-6-luna": ("low", "medium", "high", "xhigh", "max")}
    runner = AppDraftServices(draft_world.services)
    assert runner.fit_effort("codex_cli", "gpt-6-luna", "ultra") == "max"
    # The app's own model, or a name a person typed, only gets the levels that every model of the app has.
    draft_world.services.usage.codex_models["gpt-6-sol"] = ("low", "medium", "high", "xhigh", "max", "ultra")
    assert runner.fit_effort("codex_cli", "gpt-6-sol", "ultra") == "ultra"
    assert runner.fit_effort("codex_cli", "unlisted-model", "ultra") == "max"
    assert runner.fit_effort("codex_cli", None, "ultra") == "max"
    # A model that the app refused is not in the menu, so its levels do not count either.
    draft_world.services.usage.codex_models["gpt-6-gone"] = ("low",)
    assert runner.fit_effort("codex_cli", "unlisted-model", "ultra") == "low"
    gone.append("gpt-6-gone")
    assert runner.fit_effort("codex_cli", "unlisted-model", "ultra") == "max"


def test_heavy_level_expands_the_actual_task_timeout(draft_world, monkeypatch):
    _efforts(draft_world, monkeypatch, ("low", "xhigh"))
    body = {"text": "A research office", "executor_id": "claude_cli", "effort": "xhigh"}
    response, _ = draft_approved(draft_world, body)
    assert response.status_code == 200 and draft_world.captured["runs"][-1][3]["timeout_seconds"] == 360


def test_preflight_refusal_remembers_the_asked_level(step_world, monkeypatch):
    monkeypatch.setattr(step_world.services.review_requests, "enforces_read_only", lambda _id: False)
    run_id = waiting(step_world)
    response = step_post(step_world, run_id, {"executor_id": "claude_cli", "effort": "ultra"})
    assert response.json()["reason"] == "app_unavailable" and response.json()["effort"] == "ultra"
    status = step_world.client.get(f"/gui/api/runs/{run_id}/app-step", headers=step_world.headers).json()
    assert status["state"] == "failed" and status["effort"] == "ultra"


def test_failed_step_keeps_the_fitted_level(step_world, monkeypatch):
    _efforts(step_world, monkeypatch)
    step_world.outcome["outcome"] = "timeout"
    run_id = waiting(step_world)
    response, _ = step_approved(step_world, run_id, {"executor_id": "claude_cli", "effort": "max"})
    assert response.json()["reason"] == "timeout" and response.json()["effort"] == "high"
    status = step_world.client.get(f"/gui/api/runs/{run_id}/app-step", headers=step_world.headers).json()
    assert status["state"] == "failed" and status["effort"] == "high"


def test_working_step_reports_the_fitted_level(step_world, monkeypatch):
    _efforts(step_world, monkeypatch)
    started, release = Event(), Event()

    def blocked(task_id, executor_id, model, **kwargs):
        started.set()
        assert release.wait(5)
        return {"outcome": "submitted"}

    monkeypatch.setattr(step_world.services.executors, "run_task", blocked)
    run_id = waiting(step_world)
    body = {"executor_id": "claude_cli", "effort": "max"}
    challenge = click_request(step_post(step_world, run_id, body))
    approval_id = approve_click(step_world.services, challenge)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(step_post, step_world, run_id, {**body, "approval_id": approval_id})
        assert started.wait(5)
        status = step_world.client.get(f"/gui/api/runs/{run_id}/app-step", headers=step_world.headers).json()
        assert status["state"] == "working" and status["effort"] == "high"
        release.set()
        assert future.result(timeout=5).json()["reason"] == ""


def test_status_clears_level_on_a_new_start_without_one(step_world, monkeypatch):
    _efforts(step_world, monkeypatch)
    run_id = waiting(step_world)
    response, _ = step_approved(step_world, run_id, {"executor_id": "claude_cli", "effort": "high"})
    assert response.json()["effort"] == "high"
    step_world.services.runs.request_changes(run_id, "Change the ending.")
    assert step_world.services.runs._bundle_runtime("pilot-office__writing").worker.process_once()
    response, _ = step_approved(step_world, run_id, {"executor_id": "claude_cli"})
    assert response.status_code == 200 and "effort" not in response.json()
    assert "effort" not in step_world.client.get(f"/gui/api/runs/{run_id}/app-step", headers=step_world.headers).json()
    assert "effort" not in step_world.calls[-1][3]


@pytest.mark.parametrize("effort", ["hi!", "banana", "High", ""])
def test_a_level_with_no_known_name_is_refused_before_the_click_and_starts_nothing(draft_world, step_world, effort):
    assert draft_post(draft_world, {"text": "Office", "executor_id": "claude_cli", "effort": effort}).status_code == 422
    run_id = waiting(step_world)
    assert step_post(step_world, run_id, {"executor_id": "claude_cli", "effort": effort}).status_code == 422
    assert draft_world.client.post("/gui/api/offices/draft/review", headers=draft_world.headers,
        json={"text": "Review", "draft": {}, "executor_id": "claude_cli", "effort": effort}).status_code == 422
    assert draft_world.captured["runs"] == [] and step_world.calls == []


def test_agy_has_no_effort_when_descriptor_has_no_closed_list(draft_world, monkeypatch):
    monkeypatch.setattr(draft_world.services.executors, "_effort_view", lambda *_args: None)
    runner = AppDraftServices(draft_world.services)
    assert runner.fit_effort("antigravity_cli", "test-model", "high") is None
    body = {"text": "A research office", "executor_id": "antigravity_cli", "model": "test-model", "effort": "high"}
    response, _ = draft_approved(draft_world, body)
    assert response.status_code == 200 and "effort" not in response.json()
    assert "effort" not in draft_world.captured["runs"][-1][3]


def test_configured_office_draft_ignores_the_effort_field(draft_world):
    body = {"text": "A research office"}
    plain = draft_post(draft_world, body)
    with_effort = draft_post(draft_world, {**body, "effort": "max"})
    assert with_effort.status_code == plain.status_code
    assert with_effort.json() == plain.json()
    assert not draft_world.captured["runs"]
