# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Executor status includes the latest summary and nonempty report fields."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from multiagent.services import ServiceError
from multiagent.services import executors as executor_service
from multiagent.services import tasks as task_service
from multiagent.services.availability import FOREGROUND_RUNNING
from test_gui_executor_launch import GUI_LAUNCH, GuiWorld

NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_every_state_and_outcome_the_status_can_return_has_plain_words_in_both_languages():
    # GUI5-T30: the tracking card shows these labels in simple mode instead of the raw values the status endpoint returns.
    states = sorted(set(task_service.STATES) | set(task_service.STATUSES))
    outcomes = sorted(set(executor_service._FAILURE_OUTCOMES) | {"failed", "submitted", "waiting_turn", FOREGROUND_RUNNING})
    model = json.dumps((STATIC_DIR / "js" / "new-session-model.js").as_uri())
    i18n = json.dumps((STATIC_DIR / "js" / "i18n.js").as_uri())
    script = f"""
      const {{ setLanguage }} = await import({i18n});
      const m = await import({model});
      const out = {{}};
      for (const lang of ["en", "es"]) {{
        setLanguage(lang);
        out[lang] = {{
          states: Object.fromEntries({json.dumps(states)}.map((code) => [code, m.executorTaskStateText({{ state: code, status: code }})])),
          open: m.executorTaskStateText({{ state: "open", status: "ready" }}),
          outcomes: Object.fromEntries({json.dumps(outcomes)}.map((code) => [code, m.executorOutcomeText(code)])),
          unknownState: m.executorTaskStateText({{ state: "new_state", status: "new_status" }}),
          unknownOutcome: m.executorOutcomeText("new_outcome"),
        }};
      }}
      console.log(JSON.stringify(out));
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    for lang in ("en", "es"):
        labels = out[lang]
        for kind, codes, fallback in (("states", states, labels["unknownState"]),
                                      ("outcomes", outcomes, labels["unknownOutcome"])):
            for code in codes:
                text = labels[kind][code]
                assert text and text != fallback and "_" not in text and code not in text, (lang, code, text)
        assert labels["open"] == labels["states"]["ready"]
        assert "new_" not in labels["unknownState"] + labels["unknownOutcome"]
    assert out["en"]["states"]["needs_changes"] != out["es"]["states"]["needs_changes"]


@pytest.fixture
def world(tmp_path, monkeypatch):
    instance = GuiWorld(tmp_path, monkeypatch)
    yield instance
    instance.client.close()
    instance.services.runs.close()


def test_status_exposes_only_the_latest_submitted_summary(world):
    services = world.services
    services.tasks.create_group("G", "Group", actor="user", authorized=True)
    services.tasks.create_task("G", "T1", "Task", actor="user")
    url = GUI_LAUNCH + "/T1"
    before = world.client.get(url, headers=world.auth)
    assert before.status_code == 200 and before.json()["latest_result"] is None

    services.tasks.transition("T1", "claim", actor="agent:a")
    services.tasks.transition("T1", "start", actor="agent:a")
    services.envelopes.submit_result("T1", {"summary": "First.", "decisions": ["private"]}, actor="agent:a")
    services.tasks.transition("T1", "request_changes", actor="user")
    services.tasks.transition("T1", "start", actor="agent:a")
    services.envelopes.submit_result("T1", {"summary": "Second <script>x()</script>",
                                            "decisions": ["private"]}, actor="agent:a")
    assert [row["attempt"] for row in services.envelopes.list_results("T1", latest_only=True)] == [2]
    assert [row["attempt"] for row in services.envelopes.list_results("T1")] == [2, 1]

    response = world.client.get(url, headers=world.auth)
    assert response.status_code == 200
    assert response.json()["latest_result"] == {
        "summary": "Second <script>x()</script>", "attempt": 2, "ref": "result://T1/2"}
    assert "private" not in response.text
    assert "patch" not in response.text


def test_missing_task_and_result_keep_explicit_errors(world):
    response = world.client.get(GUI_LAUNCH + "/missing", headers=world.auth)
    assert response.status_code == 404 and response.json()["detail"]["code"] == "not_found"
    services = world.services
    services.tasks.create_group("G", "Group", actor="user", authorized=True)
    services.tasks.create_task("G", "T1", "Task", actor="user")
    assert world.client.get(GUI_LAUNCH + "/T1", headers=world.auth).json()["latest_result"] is None
    with pytest.raises(ServiceError) as caught:
        services.envelopes.get_result("T1")
    assert caught.value.code == "not_found"


def test_status_includes_optional_report_fields_from_stored_result(world):
    services = world.services
    services.tasks.create_group("G", "Group", actor="user", authorized=True)
    services.tasks.create_task("G", "T1", "Task", actor="user")
    services.tasks.transition("T1", "claim", actor="agent:a")
    services.tasks.transition("T1", "start", actor="agent:a")
    services.envelopes.submit_result("T1", {
        "summary": "Reviewed.", "verdict": "ready", "risks": ["Retry may delay output"],
        "usage": {"tokens": 42}, "paths": ["report://review.md", "reports/notes.txt"],
    }, actor="agent:a")

    response = world.client.get(GUI_LAUNCH + "/T1", headers=world.auth)
    assert response.status_code == 200
    assert response.json()["latest_result"] == {
        "summary": "Reviewed.", "attempt": 1, "ref": "result://T1/1",
        "task_id": "T1", "verdict": "ready", "risks": ["Retry may delay output"],
        "usage": {"tokens": 42}, "paths": ["report://review.md", "reports/notes.txt"],
    }


def test_empty_optional_report_fields_keep_legacy_status_shape(world):
    services = world.services
    services.tasks.create_group("G", "Group", actor="user", authorized=True)
    services.tasks.create_task("G", "T1", "Task", actor="user")
    services.tasks.transition("T1", "claim", actor="agent:a")
    services.tasks.transition("T1", "start", actor="agent:a")
    services.envelopes.submit_result("T1", {
        "summary": "No report.", "risks": [], "usage": {}, "paths": [],
    }, actor="agent:a")
    response = world.client.get(GUI_LAUNCH + "/T1", headers=world.auth)
    assert response.status_code == 200
    assert response.json()["latest_result"] == {
        "summary": "No report.", "attempt": 1, "ref": "result://T1/1",
    }
