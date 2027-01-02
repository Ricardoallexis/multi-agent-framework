# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T83: of two decisions on the same wait only the first one counts, whatever window, command or process it comes from."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import threading

from fastapi.testclient import TestClient
import pytest

from multiagent import cli
from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.contracts import ExecutionMode, HumanStepSubmission, OUTPUT_SCHEMAS
from multiagent.errors import HumanSubmissionError, InvalidStateTransition
from multiagent.run_request import RunRequest
from multiagent.run_service import WaitSeen
from multiagent.services import ApplicationServices, ServiceError

from backends.conformance import (  # tests/ is on sys.path, as for session_fixtures
    advance,
    backend_system,  # noqa: F401 - fixture
    create_run,
    events,
    open_peer,
    usage,
)
from test_gui_runs import CONTENT, POST_INPUTS, env, guided_run, post, process  # noqa: F401 - ``env`` is a fixture

TABLES = ("human_step_requests", "human_step_submissions", "run_steps", "artifacts", "run_events", "telemetry")


@pytest.fixture(params=["native", "mock"])
def system(request, tmp_path):
    return request.getfixturevalue("backend_system")


def waiting_for_a_person(system, *also):
    run = create_run(system, "human_step",
                     step_modes={name: ExecutionMode.HUMAN_GUIDED for name in ("human", *also)})
    paused = advance(system, run["id"])
    assert (paused["waiting_reason"], paused["waiting_step"], paused["waiting_attempt"]) == ("execute_step", "human", 1)
    return run["id"]


def waiting_for_a_review(system):
    run = create_run(system, "checkpoint")
    assert advance(system, run["id"])["waiting_reason"] == "review"
    return run["id"]


def answer(system, title):
    data = system.adapter.generate_structured(
        spec=None, prompt="", output_schema=OUTPUT_SCHEMAS["ContentOutput"]).parsed.model_dump(mode="json")
    return HumanStepSubmission(raw_response=json.dumps({**data, "title": title}), provider="person")


def rows(system, run_id):
    """Every row of the run, so that a decision that lost is seen to have changed none."""
    with system.store.db.connect() as conn:
        saved = {table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table} WHERE run_id=? ORDER BY rowid", (run_id,))]
                 for table in TABLES}
        saved["runs"] = [tuple(row) for row in conn.execute("SELECT * FROM runs WHERE id=?", (run_id,))]
    return saved


def files(system, run_id):
    return {path.name: path.read_text(encoding="utf-8") for path in (system.settings.runs_dir / run_id).iterdir()}


def overtaken(monkeypatch, target, name, other):
    """The first caller that comes back from ``target.name`` has read the run and decided nothing: ``other`` goes whole first."""
    original, waiting = getattr(target, name), [other]

    def held(*args, **kwargs):
        result = original(*args, **kwargs)
        if waiting:
            waiting.pop()()
        return result

    monkeypatch.setattr(target, name, held)


# --- A4: two answers to the same step --------------------------------------------------------------------------------------

def test_of_two_answers_to_the_same_step_the_late_one_changes_nothing(system, monkeypatch):
    run_id, other, kept = waiting_for_a_person(system), open_peer(system), {}

    def the_other_window():
        other.service.human_submit(run_id, answer(system, "The answer that won"))
        kept.update(rows=rows(system, run_id), files=files(system, run_id))

    overtaken(monkeypatch, system.backend, "_validate_human_response", the_other_window)
    with pytest.raises(HumanSubmissionError, match="not waiting"):
        system.service.human_submit(run_id, answer(system, "The answer that came late"))
    assert rows(system, run_id) == kept["rows"]
    assert files(system, run_id) == kept["files"]
    assert not [name for name, text in kept["files"].items() if "came late" in text]


@pytest.mark.parametrize("apart", [False, True], ids=["one-process", "two-processes"])
def test_two_answers_at_once_leave_one_answer_everywhere(system, monkeypatch, apart):
    if apart:       # two processes share no lock of Python: only the database decides
        monkeypatch.setattr("multiagent.db.database._write_lock", lambda path: threading.Lock())
    run_id, windows = waiting_for_a_person(system), [system, open_peer(system)]
    both_read_the_wait = threading.Barrier(2, timeout=20)
    for window in windows:
        overtaken(monkeypatch, window.backend, "_validate_human_response", both_read_the_wait.wait)
    titles = ["Answer of window one", "Answer of window two"]
    with ThreadPoolExecutor(2) as pool:
        sent = [pool.submit(window.service.human_submit, run_id, answer(system, title))
                for window, title in zip(windows, titles)]
        failures = [item.exception(timeout=60) for item in sent]
    assert sorted(type(item).__mro__[1].__name__ if item else "" for item in failures) == ["", "HumanSubmissionError"]
    won = titles[failures.index(None)]
    run = system.store.get_run(run_id)
    assert (run["status"], run["current_step"]) == ("queued", 1)
    assert [item["data"]["title"] for item in run["artifacts"]] == [won]
    assert system.store.latest_step_output(run_id, "human")["title"] == won
    assert [len(events(run, kind)) for kind in ("human_step_submitted", "step_completed")] == [1, 1]
    assert len(rows(system, run_id)["human_step_submissions"]) == len(usage(system, run_id)) == 1
    lost = titles[1 - titles.index(won)]
    assert won in (system.settings.data_dir / run["artifacts"][0]["path"]).read_text(encoding="utf-8")
    assert not [name for name, text in files(system, run_id).items() if lost in text]


def test_an_invalid_answer_keeps_its_own_record_and_not_the_file_of_the_one_that_won(system, monkeypatch):
    run_id, other = waiting_for_a_person(system), open_peer(system)
    original, waiting = Path.glob, [lambda: other.service.human_submit(run_id, answer(system, "The answer that won"))]

    def counted(self, pattern, **kwargs):
        found = list(original(self, pattern, **kwargs))
        if "_HUMAN_RAW" in pattern and waiting:
            waiting.pop()()
        return iter(found)

    monkeypatch.setattr(Path, "glob", counted)
    with pytest.raises(HumanSubmissionError, match="does not satisfy"):
        system.service.human_submit(run_id, HumanStepSubmission(raw_response="no json at all"))
    run = system.store.get_run(run_id)
    [good], [bad] = events(run, "human_step_submitted"), events(run, "human_submission_invalid")
    saved = [(system.settings.data_dir / item["payload"]["raw_path"]).read_text(encoding="utf-8") for item in (good, bad)]
    assert "The answer that won" in saved[0] and "no json at all" in saved[1]


@pytest.mark.parametrize("table", ["human_step_submissions", "run_steps", "artifacts", "run_events"])
def test_an_answer_that_cannot_be_saved_leaves_the_step_waiting_for_the_next_one(system, table):
    run_id = waiting_for_a_person(system)
    before = rows(system, run_id)
    with system.store.db.connect() as conn:
        conn.execute(f"CREATE TRIGGER refused BEFORE INSERT ON {table} BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END")
        conn.commit()
    with pytest.raises(sqlite3.IntegrityError, match="synthetic failure"):
        system.service.human_submit(run_id, answer(system, "The answer that was not saved"))
    assert rows(system, run_id) == before
    with system.store.db.connect() as conn:
        conn.execute("DROP TRIGGER refused")
        conn.commit()
    run = system.service.human_submit(run_id, answer(system, "The answer sent again"))
    assert (run["status"], run["artifacts"][0]["data"]["title"]) == ("queued", "The answer sent again")
    assert "The answer sent again" in (system.settings.data_dir / run["artifacts"][0]["path"]).read_text(encoding="utf-8")


def test_an_answer_never_revives_a_run_that_was_cancelled_meanwhile(system, monkeypatch):
    run_id, other, kept = waiting_for_a_person(system), open_peer(system), {}

    def cancelled():
        other.service.cancel(run_id)
        kept.update(rows(system, run_id))

    overtaken(monkeypatch, system.backend, "_validate_human_response", cancelled)
    with pytest.raises(HumanSubmissionError, match="not waiting"):
        system.service.human_submit(run_id, answer(system, "Too late"))
    assert rows(system, run_id) == kept


@pytest.fixture(params=["native", "mock"])
def services(tmp_path, request):
    settings = Settings(_env_file=None, local_dir=tmp_path / request.param, execution_backend=request.param, worker_enabled=False,
                        mock_mode=True, gemini_api_key="", openai_api_key="", openai_enabled=False)
    result = ApplicationServices.create(settings, dry_run=True)
    yield result
    result.runs.close()


def post_waiting_for_a_person(services):
    run = services.runs.create(RunRequest(project_name="Fixture", workflow_id="social_post", inputs=POST_INPUTS,
                                          execution_mode="human_guided"))
    assert services.system.worker.process_once()
    assert services.runs.get(run["id"])["waiting_reason"] == "execute_step"
    return run["id"]


def test_the_api_answers_the_same_to_an_answer_that_lost_and_to_one_that_arrives_later(services, monkeypatch):
    run_id = post_waiting_for_a_person(services)
    engine = services.runs._find(run_id).service.engine
    url, body = f"/api/v1/runs/{run_id}/human-submit", {"raw_response": json.dumps(CONTENT)}
    with TestClient(create_app(services=services, gui=False), base_url="http://localhost") as client:
        overtaken(monkeypatch, engine, "_validate_human_response",
                  lambda: services.runs.human_submit(run_id, HumanStepSubmission(raw_response=json.dumps(CONTENT))))
        lost, late = client.post(url, json=body), client.post(url, json=body)
    assert (lost.status_code, lost.json()) == (late.status_code, late.json())
    assert lost.status_code == 409 and lost.json()["detail"]["code"] == "invalid_state"
    assert lost.json()["detail"]["details"] == {"reason": "not_waiting"}


# --- S2: an answer names the step it was written for ---------------------------------------------------------------------------

def test_an_answer_that_names_its_step_never_falls_on_the_next_one(system):
    run_id = waiting_for_a_person(system, "second")
    system.service.human_submit(run_id, answer(system, "First step"), step_id="human", attempt=1)
    assert advance(system, run_id)["waiting_step"] == "second"
    before = rows(system, run_id), files(system, run_id)
    for named in ({"step_id": "human", "attempt": 1}, {"step_id": "second", "attempt": 2}):
        with pytest.raises(HumanSubmissionError, match="not waiting"):
            system.service.human_submit(run_id, answer(system, "Too late"), **named)
    assert (rows(system, run_id), files(system, run_id)) == before
    run = system.service.human_submit(run_id, answer(system, "Second step"))      # without a name, the step that waits
    assert [item["data"]["title"] for item in run["artifacts"]] == ["First step", "Second step"]


def of_an_older_host(engine, monkeypatch, wrapped=False):
    """A backend that a host registered before an answer could name its step: its methods do not take the names. Wrapped by
    the host in a function of its own, it says that it takes anything and fails all the same."""
    submit, external = engine.submit_human_step, engine.external_output

    def old_submit(run_id, submission):
        return submit(run_id, submission)

    def old_external(run_id, output, commit=False):
        return external(run_id, output, commit=commit)

    for name, old in (("submit_human_step", old_submit), ("external_output", old_external)):
        monkeypatch.setattr(engine, name, (lambda *args, _old=old, **kwargs: _old(*args, **kwargs)) if wrapped else old)


@pytest.mark.parametrize("wrapped", [False, True])
def test_a_backend_that_does_not_take_the_name_of_the_step_still_gets_only_the_answers_to_it(system, monkeypatch, wrapped):
    of_an_older_host(system.backend, monkeypatch, wrapped)
    run_id = waiting_for_a_person(system, "second")
    system.service.human_submit(run_id, answer(system, "First step"), step_id="human", attempt=1)
    assert advance(system, run_id)["waiting_step"] == "second"
    before = rows(system, run_id), files(system, run_id)
    for named in ({"step_id": "human", "attempt": 1}, {"step_id": "second", "attempt": 2}):
        with pytest.raises(HumanSubmissionError, match="not waiting"):
            system.service.human_submit(run_id, answer(system, "Too late"), **named)
    assert (rows(system, run_id), files(system, run_id)) == before
    run = system.service.human_submit(run_id, answer(system, "Second step"), step_id="second", attempt=1)
    assert [item["data"]["title"] for item in run["artifacts"]] == ["First step", "Second step"]


@pytest.mark.parametrize("wrapped", [False, True])
def test_a_backend_that_does_not_take_the_wait_still_takes_an_external_output(services, monkeypatch, wrapped):
    run_id = post_waiting_for_a_person(services)
    of_an_older_host(services.runs._find(run_id).service.engine, monkeypatch, wrapped)
    for title in ("For the step that waits", "For the review of that step"):
        preview = services.runs.external_output_preview(run_id, {**CONTENT, "title": title})
        services.runs.external_output_confirm(run_id, preview["id"], actor="user:fixture")
        run = services.runs.get(run_id)
        assert (run["waiting_reason"], services.system.store.latest_step_output(run_id, run["waiting_step"])["title"]) == ("review", title)


def redone_by_the_person(services, run_id):
    """Another window answers the step and asks for a change: the run waits for the same step again, in another attempt."""
    services.runs.human_submit(run_id, HumanStepSubmission(raw_response=json.dumps(CONTENT)))
    services.runs.request_changes(run_id, "Change the ending.")
    assert services.system.worker.process_once()


@pytest.mark.parametrize("moved", [redone_by_the_person, lambda services, run_id: services.runs.human_submit(
    run_id, HumanStepSubmission(raw_response=json.dumps(CONTENT)))], ids=["another-attempt", "under-review"])
def test_an_external_output_never_falls_on_another_wait_than_the_one_it_was_checked_for(services, monkeypatch, moved):
    run_id = post_waiting_for_a_person(services)
    preview, store, kept = services.runs.external_output_preview(run_id, CONTENT), services.system.store, {}

    def the_other_window():
        moved(services, run_id)
        kept.update(store.get_run(run_id))

    with monkeypatch.context() as patch:
        overtaken(patch, services.runs, "_external_now", the_other_window)
        with pytest.raises(ServiceError) as caught:
            services.runs.external_output_confirm(run_id, preview["id"], actor="user:fixture")
    assert (caught.value.code, caught.value.status) == ("invalid_state", 409)
    assert store.get_run(run_id) == kept


@pytest.mark.parametrize("other_door", ["approve", "external"])
def test_an_external_output_never_replaces_a_result_that_was_decided_meanwhile(services, monkeypatch, other_door):
    run_id, store, kept = post_waiting_for_a_person(services), services.system.store, {}
    services.runs.human_submit(run_id, HumanStepSubmission(raw_response=json.dumps(CONTENT)))
    first, second = (services.runs.external_output_preview(run_id, {**CONTENT, "title": title})
                     for title in ("External result one", "External result two"))

    def the_other_window():
        if other_door == "approve":
            services.runs.approve(run_id)
        else:
            services.runs.external_output_confirm(run_id, second["id"], actor="user:fixture")
        kept.update(run=store.get_run(run_id), steps=store.list_step_attempts(run_id, first["step_id"]),
                    files=files(services, run_id))

    overtaken(monkeypatch, services.runs._find(run_id).service.engine, "_validate_human_response", the_other_window)
    with pytest.raises(ServiceError) as caught:
        services.runs.external_output_confirm(run_id, first["id"], actor="user:fixture")
    assert (caught.value.code, caught.value.status) == ("invalid_state", 409)
    assert store.get_run(run_id) == kept["run"]
    assert store.list_step_attempts(run_id, first["step_id"]) == kept["steps"]
    assert files(services, run_id) == kept["files"]


# --- M10: a rejection or a cancellation that arrives late --------------------------------------------------------------------

def test_a_late_rejection_never_undoes_an_approval(system, monkeypatch):
    run_id, other, kept = waiting_for_a_review(system), open_peer(system), {}

    def approved():
        other.service.approve(run_id)
        kept.update(rows(system, run_id))

    overtaken(monkeypatch, system.store, "get_run", approved)
    with pytest.raises(InvalidStateTransition, match="changed"):
        system.service.reject(run_id, "Not this one")
    assert rows(system, run_id) == kept
    assert advance(system, run_id)["status"] == "completed"


def test_a_late_rejection_of_one_step_never_reaches_the_next_one(system, monkeypatch):
    """Both waits are of the first attempt: what tells them apart is the step."""
    run_id, other, kept = waiting_for_a_person(system, "second"), open_peer(system), {}

    def answered():
        other.service.human_submit(run_id, answer(system, "First step"))
        assert advance(other, run_id)["waiting_step"] == "second"
        kept.update(rows(system, run_id))

    overtaken(monkeypatch, system.store, "get_run", answered)
    with pytest.raises(InvalidStateTransition, match="changed"):
        system.service.reject(run_id, "Not this one")
    assert rows(system, run_id) == kept


def test_a_rejection_is_saved_whole_or_not_at_all(system):
    run_id = waiting_for_a_review(system)
    before = rows(system, run_id)
    with system.store.db.connect() as conn:
        conn.execute("CREATE TRIGGER refused BEFORE INSERT ON run_events BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END")
        conn.commit()
    with pytest.raises(sqlite3.IntegrityError, match="synthetic failure"):
        system.service.reject(run_id, "Not this one")
    assert rows(system, run_id) == before


@pytest.mark.parametrize("force", [False, True])
def test_a_late_cancellation_never_undoes_a_run_that_finished(system, monkeypatch, force):
    run_id, other, kept = waiting_for_a_review(system), open_peer(system), {}

    def finished():
        other.service.approve(run_id)
        assert advance(other, run_id)["status"] == "completed"
        kept.update(rows(system, run_id))

    overtaken(monkeypatch, system.store, "get_run", finished)
    assert system.service.cancel(run_id, force=force)["status"] == "completed"
    assert rows(system, run_id) == kept


@pytest.mark.parametrize("force", [False, True])
def test_a_run_that_was_rejected_or_cancelled_stays_as_it_ended(system, force):
    rejected, cancelled = waiting_for_a_review(system), waiting_for_a_review(system)
    assert system.service.reject(rejected, "Not this one")["status"] == "rejected"
    assert system.service.cancel(cancelled)["status"] == "cancelled"
    before = rows(system, rejected), rows(system, cancelled)
    for run_id in (rejected, cancelled):                  # straight to the store: the service looks at the run before
        system.store.cancel_run(run_id, force=force)
    assert (rows(system, rejected), rows(system, cancelled)) == before


@pytest.mark.parametrize("status", ["interrupted", "paused", "queued"])
def test_a_run_that_nobody_is_running_is_cancelled_at_once(system, status):
    run_id = create_run(system)["id"]
    system.store.update_run(run_id, status=status)
    run = system.service.cancel(run_id)
    assert (run["status"], len(events(run, "workflow_cancelled"))) == ("cancelled", 1)


def test_a_cancellation_that_finds_the_run_already_started_asks_it_to_stop(system, monkeypatch):
    run_id = create_run(system)["id"]
    overtaken(monkeypatch, system.store, "get_run", lambda: system.store.update_run(run_id, status="running"))
    run = system.service.cancel(run_id)
    assert (run["status"], run["cancel_requested"]) == ("running", 1)
    assert events(run, "cancel_requested") and not events(run, "workflow_cancelled")


# --- M10, a window that was left open: its decision names the wait it was showing ---------------------------------------------

DECISIONS = {
    "approve": lambda service, run_id, seen: service.approve(run_id, seen=seen),
    "changes": lambda service, run_id, seen: service.changes(run_id, "Shorter", seen=seen),
    "regenerate": lambda service, run_id, seen: service.changes(run_id, "", regenerate=True, seen=seen),
    "reject": lambda service, run_id, seen: service.reject(run_id, "Not this one", seen=seen),
}


def on_the_screen(system, run_id):
    run = system.store.get_run(run_id)
    return WaitSeen(run["waiting_reason"], run["waiting_step"], run["waiting_attempt"])


@pytest.mark.parametrize("decision", DECISIONS)
def test_a_decision_about_a_text_that_was_redone_never_falls_on_the_new_one(system, decision):
    run_id = waiting_for_a_review(system)
    seen = on_the_screen(system, run_id)
    system.service.changes(run_id, "Another ending")
    assert advance(system, run_id)["waiting_reason"] == "review"
    before, now = rows(system, run_id), on_the_screen(system, run_id)
    assert now == seen._replace(attempt=2)
    with pytest.raises(InvalidStateTransition, match="no longer waits"):
        DECISIONS[decision](system.service, run_id, seen)
    assert rows(system, run_id) == before
    DECISIONS[decision](system.service, run_id, now)
    assert rows(system, run_id) != before


def test_a_rejection_of_a_step_nobody_had_written_never_falls_on_what_was_written(system):
    """The step and the attempt are the same: what tells the two waits apart is their reason."""
    run_id = create_run(system, "checkpoint", execution_mode=ExecutionMode.HUMAN_GUIDED)["id"]
    advance(system, run_id)
    seen = on_the_screen(system, run_id)
    system.service.human_submit(run_id, answer(system, "An answer"))
    now, before = on_the_screen(system, run_id), rows(system, run_id)
    assert (seen.reason, now) == ("execute_step", seen._replace(reason="review"))
    with pytest.raises(InvalidStateTransition, match="no longer waits"):
        system.service.reject(run_id, seen=seen)
    assert rows(system, run_id) == before


@pytest.mark.parametrize("named", [{"reason": ""}, {"reason": "approval_pending"}, {"reason": None}, {"step_id": None}, {"attempt": None}])
def test_a_review_has_three_names_and_what_is_not_named_is_not_compared(system, named):
    run_id = waiting_for_a_review(system)
    assert system.service.reject(run_id, seen=on_the_screen(system, run_id)._replace(**named))["status"] == "rejected"


@pytest.mark.parametrize("path,body", [("approve", {}), ("changes", {"feedback": "Shorter"}), ("regenerate", {}), ("reject", {})])
def test_the_page_decides_only_on_the_wait_it_was_showing(env, path, body):
    run_id = guided_run(env)

    def written():
        view = post(env, f"/runs/{run_id}/human-submit", {"raw_response": json.dumps(CONTENT)}).json()
        assert view["waiting"]["reason"] == "review"
        return {"waiting_reason": "review", "step_id": view["waiting"]["step_id"], "attempt": view["waiting"]["attempt"]}

    shown = written()
    assert post(env, f"/runs/{run_id}/changes", {"feedback": "Another ending"}).status_code == 200
    process(env)
    now, before = written(), env.services.runs.get(run_id)
    for old in (shown, {**now, "waiting_reason": "execute_step"}, {**now, "step_id": "another"}):
        refused = post(env, f"/runs/{run_id}/{path}", {**body, **old})
        assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "invalid_state"), refused.text
    assert env.services.runs.get(run_id) == before
    taken = post(env, f"/runs/{run_id}/{path}", {**body, **now})
    assert taken.status_code == 200, taken.text
    assert env.services.runs.get(run_id) != before


def test_the_command_line_names_the_step_only_when_it_is_told_to(monkeypatch, tmp_path):
    """A server that was not updated yet refuses a request with words it does not know."""
    sent, file = [], tmp_path / "answer.json"
    file.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cli, "_api_json", lambda method, path, **kwargs: sent.append(kwargs["json_body"]) or {})
    for named in ([], ["--step", "draft"], ["--attempt", "2"]):
        cli.main(["human-submit", "run-1", "--file", str(file), *named])
    assert [{key: body[key] for key in ("step_id", "attempt") if key in body} for body in sent] == [
        {}, {"step_id": "draft"}, {"attempt": 2}]


# --- what follows from a decision --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("decision,told", [
    ("answer", ["human_step_submitted", "step_completed"]), ("external", ["step_completed", "checkpoint"]),
    ("reject", ["human_rejected"]), ("cancel", ["workflow_cancelled"])])
def test_the_open_windows_are_told_of_every_decision_once_it_is_saved(system, decision, told):
    run_id = waiting_for_a_person(system) if decision == "answer" else waiting_for_a_review(system)
    saved = len(system.store.get_run(run_id)["events"])
    heard = []
    system.store.db.event_listeners.append(lambda run, kind, payload, event_id: heard.append((kind, event_id)))
    if decision == "answer":
        system.service.human_submit(run_id, answer(system, "An answer"))
    elif decision == "external":
        system.backend.external_output(run_id, json.loads(answer(system, "An external result").raw_response), commit=True)
    else:
        getattr(system.service, decision)(run_id)
    added = system.store.get_run(run_id)["events"][saved:]
    assert [kind for kind, _ in heard] == told == [item["event_type"] for item in added]


def test_nothing_of_the_wait_is_left_once_it_is_decided(system):
    rejected = system.service.reject(waiting_for_a_review(system), "Not this one")
    assert (rejected["waiting_reason"], rejected["waiting_step"], rejected["waiting_attempt"]) == ("", "", None)
    run_id = waiting_for_a_person(system)
    system.store.update_run(run_id, revision_feedback="A correction of before")
    assert system.service.human_submit(run_id, answer(system, "An answer"))["revision_feedback"] == ""


def test_an_external_result_replaces_the_file_of_one_that_was_not_saved(system):
    run_id = waiting_for_a_review(system)
    [reviewed] = system.store.get_run(run_id)["artifacts"]
    left = system.settings.data_dir / reviewed["path"].replace("attempt1", "attempt2")
    left.write_text("half of another result", encoding="utf-8")
    run = system.backend.external_output(run_id, json.loads(answer(system, "An external result").raw_response), commit=True)
    assert (run["waiting_attempt"], run["artifacts"][-1]["data"]["title"]) == (2, "An external result")
    assert "An external result" in left.read_text(encoding="utf-8") and "half of another" not in left.read_text(encoding="utf-8")


@pytest.mark.parametrize("system", ["native"], indirect=True)
def test_the_review_of_an_answer_has_its_deadline_like_any_other(system):
    system.backend.approval_timeout_seconds = 3600
    run = create_run(system, "checkpoint", step_modes={"first": ExecutionMode.HUMAN_GUIDED})
    waiting = advance(system, run["id"])
    assert waiting["waiting_reason"] == "execute_step", waiting["error"]
    asked = system.service.human_submit(run["id"], answer(system, "An answer"))
    assert asked["waiting_reason"] == "approval_pending"
    left = datetime.fromisoformat(asked["attention"]["deadline"]) - datetime.now(timezone.utc)
    assert timedelta(minutes=50) < left < timedelta(minutes=70)      # the clock of the PC may be set back a little in between
