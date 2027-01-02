"""Persistent run behavior required of each registered execution backend."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import stat
import sys

import pytest

from multiagent.backends import CAPABILITY_EVENTS, REQUIRED_EVENTS
from multiagent.contracts import ExecutionMode, HumanStepSubmission, OUTPUT_SCHEMAS
from multiagent.errors import HumanSubmissionError
from multiagent.worker import LocalWorker

from backends.conformance import (  # tests/ is on sys.path, as for session_fixtures
    advance,
    backend_system,
    create_run,
    die_before,
    events,
    open_peer,
    restart,
    steps,
    stop_workers,
    usage,
    wait_until,
)


@pytest.fixture(params=["native", "mock"])
def system(request, tmp_path):
    # Keep the public parametrization by backend name; backend_system builds a fresh store for each case.
    return request.getfixturevalue("backend_system")


def requires(system, capability):
    if capability not in system.backend.capabilities:
        pytest.skip(f"{system.name} does not declare {capability}")


def event_types(run):
    return [event["event_type"] for event in run["events"]]


def test_events_and_step_artifacts(system):
    run = create_run(system)
    final = advance(system, run["id"])
    assert final["status"] == "completed"
    kinds = event_types(final)
    for required in ("run_started", "step_started", "step_completed", "workflow_completed"):
        assert required in REQUIRED_EVENTS
        assert required in kinds
    assert kinds.index("run_started") < kinds.index("step_started")
    assert kinds[-1] == "workflow_completed"
    started = events(final, "step_started")
    completed = events(final, "step_completed")
    assert [(e["payload"]["step_id"], e["payload"]["attempt"]) for e in started] == [
        ("first", 1), ("second", 1),
    ]
    assert [(e["payload"]["step_id"], e["payload"]["attempt"]) for e in completed] == [
        ("first", 1), ("second", 1),
    ]
    for begun, done in zip(started, completed):
        assert begun["seq"] < done["seq"]
    assert completed[0]["seq"] < started[1]["seq"]
    assert [(a["step_id"], a["attempt"]) for a in final["artifacts"]] == [
        ("first", 1), ("second", 1),
    ]
    assert [(s["step_id"], s["attempt"], s["status"]) for s in steps(system, run["id"])] == [
        ("first", 1, "completed"), ("second", 1, "completed"),
    ]


def test_usage_for_each_model_call(system):
    requires(system, "usage")
    run = create_run(system)
    final = advance(system, run["id"])
    records = usage(system, run["id"])
    assert len(records) == final["llm_calls"] == 2
    assert [(row["run_id"], row["step_id"], row["attempt"]) for row in records] == [
        (run["id"], "first", 1), (run["id"], "second", 1),
    ]


def test_function_step_conformance(system):
    run = create_run(system, "function_steps")
    final = advance(system, run["id"])
    assert final["status"] == "completed"
    assert final["llm_calls"] == 1
    assert len(usage(system, run["id"])) == 1
    assert final["artifacts"][1]["data"]["steps"]["first"] == final["artifacts"][0]["data"]
    assert events(final, "step_completed")[-1]["payload"]["function"] == "core.merge_outputs"


@pytest.mark.parametrize("limit", ["calls", "time"])
def test_budget_stops_before_second_call(system, limit):
    requires(system, "budgets")
    run = create_run(system, "checkpoint")
    first = advance(system, run["id"])
    assert first["waiting_reason"] == "review"
    system.service.approve(run["id"])
    if limit == "calls":
        with system.store.db.connect() as conn:
            conn.execute("UPDATE runs SET max_llm_calls=1 WHERE id=?", (run["id"],))
            conn.commit()
    else:
        system.store.update_run(run["id"], active_seconds=first["max_run_seconds"] + 1)
    stopped = advance(system, run["id"])
    assert stopped["status"] == "waiting_human"
    assert stopped["waiting_reason"] == "budget_exhausted"
    assert stopped["budget_exhausted"] == 1
    assert stopped["llm_calls"] == 1
    assert [(a["step_id"], a["attempt"]) for a in stopped["artifacts"]] == [("first", 1)]
    assert not events(stopped, "step_started")[-1]["payload"]["step_id"] == "second"
    assert len(usage(system, run["id"])) == 1
    assert events(stopped, CAPABILITY_EVENTS["budgets"][0])


def test_budget_without_artifact_reports_exhaustion(system):
    # The contract (docs/BACKENDS.md, Events): with nothing to show the run fails; the budget_exhausted event is
    # only for a run that waits with an artifact, and the run's budget_exhausted flag says why it failed.
    requires(system, "budgets")
    run = create_run(system)
    system.store.update_run(run["id"], active_seconds=run["max_run_seconds"] + 1)
    stopped = advance(system, run["id"])
    assert stopped["status"] == "failed"
    assert stopped["budget_exhausted"] == 1
    assert stopped["llm_calls"] == 0
    assert not stopped["artifacts"]
    assert not usage(system, run["id"])
    assert events(stopped, "workflow_failed")
    assert not events(stopped, CAPABILITY_EVENTS["budgets"][0])


def test_cancel_queued_run(system):
    requires(system, "cancellation")
    run = create_run(system)
    cancelled = system.service.cancel(run["id"])
    assert cancelled["status"] == "cancelled"
    assert "workflow_cancelled" in REQUIRED_EVENTS
    assert len(events(cancelled, "workflow_cancelled")) == 1
    assert not system.worker.process_once()
    assert not usage(system, run["id"])


def test_cancel_between_steps(system):
    requires(system, "cancellation")
    run = create_run(system)
    def cancel_after_first(event_run_id, kind, payload, event_id):
        if event_run_id == run["id"] and kind == "step_completed" and payload["step_id"] == "first":
            system.service.cancel(run["id"])

    system.store.db.event_listeners.append(cancel_after_first)
    final = advance(system, run["id"])
    assert final["status"] == "cancelled"
    assert len(events(final, "workflow_cancelled")) == 1
    assert [e["payload"]["step_id"] for e in events(final, "step_started")] == ["first"]
    assert not any(a["step_id"] == "second" for a in final["artifacts"])
    assert len(usage(system, run["id"])) <= 1


def test_cancel_after_the_last_output_is_saved_does_not_complete_the_run(system):
    """ORQ-T82: the last moment to cancel is before the run is marked completed, whatever kind its last step is."""
    requires(system, "cancellation")
    for workflow_id, last in (("two_steps", "second"), ("function_steps", "collect")):
        run = create_run(system, workflow_id)

        def cancel_when_saved(run_id, kind, payload, event_id, last=last):
            if kind == "step_completed" and payload["step_id"] == last:
                system.service.cancel(run_id)

        system.store.db.event_listeners.append(cancel_when_saved)
        try:
            final = advance(system, run["id"])
        finally:
            system.store.db.event_listeners.remove(cancel_when_saved)
        assert final["status"] == "cancelled"
        assert len(events(final, "workflow_cancelled")) == 1 and not events(final, "workflow_completed")
        assert [a["step_id"] for a in final["artifacts"]] == ["first", last]     # what was saved stays


def test_human_step_validation_and_resume(system):
    requires(system, "human_steps")
    assert callable(getattr(system.backend, "check_human_step", None))
    run = create_run(system, "human_step", step_modes={"human": ExecutionMode.HUMAN_GUIDED})
    paused = advance(system, run["id"])
    assert paused["status"] == "waiting_human"
    assert paused["waiting_reason"] == "execute_step"
    assert events(paused, CAPABILITY_EVENTS["human_steps"][0])
    before = (paused["current_step"], len(paused["artifacts"]))
    raw_before = list(system.settings.runs_dir.rglob("*_HUMAN_RAW*"))
    bad_check = system.backend.check_human_step(run["id"], "{}")
    assert bad_check["ok"] is False and bad_check["contract"] == "ContentOutput"
    assert bad_check["problems"] and any(problem["path"] != "$" for problem in bad_check["problems"])
    assert system.store.get_run(run["id"])["events"] == paused["events"]
    assert list(system.settings.runs_dir.rglob("*_HUMAN_RAW*")) == raw_before
    with pytest.raises(HumanSubmissionError):
        system.service.human_submit(run["id"], HumanStepSubmission(raw_response="not json"))
    unchanged = system.store.get_run(run["id"])
    assert (unchanged["current_step"], len(unchanged["artifacts"])) == before
    response = system.adapter.generate_structured(
        spec=None, prompt="", output_schema=OUTPUT_SCHEMAS["ContentOutput"],
    )
    assert system.backend.check_human_step(run["id"], response.raw_text) == {
        "ok": True, "contract": "ContentOutput", "problems": [],
    }
    queued = system.service.human_submit(
        run["id"], HumanStepSubmission(raw_response=response.raw_text, provider="fixture_human"),
    )
    assert queued["status"] == "queued"
    assert events(queued, CAPABILITY_EVENTS["human_steps"][1])
    final = advance(system, run["id"])
    assert final["status"] == "completed"
    assert [(a["step_id"], a["attempt"]) for a in final["artifacts"]] == [
        ("human", 1), ("second", 1),
    ]


def test_checkpoint_approval_and_rejection(system):
    requires(system, "review")
    run = create_run(system, "checkpoint")
    review = advance(system, run["id"])
    assert (review["status"], review["waiting_reason"], review["waiting_step"]) == (
        "waiting_human", "review", "first",
    )
    assert events(review, CAPABILITY_EVENTS["review"][0])
    approved = system.service.approve(run["id"])
    assert approved["status"] == "queued"
    assert advance(system, run["id"])["status"] == "completed"

    revised_run = create_run(system, "checkpoint")
    advance(system, revised_run["id"])
    comment = "Clarify the durable handoff"
    queued = system.service.changes(revised_run["id"], comment)
    assert queued["status"] == "queued"
    retry = advance(system, revised_run["id"])
    assert (retry["waiting_reason"], retry["waiting_step"], retry["waiting_attempt"]) == (
        "review", "first", 2,
    )
    assert [(a["step_id"], a["attempt"]) for a in retry["artifacts"]] == [
        ("first", 1), ("first", 2),
    ]
    recorded = [s for s in steps(system, revised_run["id"]) if s["step_id"] == "first"]
    assert [s["attempt"] for s in recorded] == [1, 2]
    assert comment in json.loads(recorded[1]["input_json"])["revision_feedback"]
    system.service.approve(revised_run["id"])
    assert advance(system, revised_run["id"])["status"] == "completed"

    rejected_run = create_run(system, "checkpoint")
    advance(system, rejected_run["id"])
    rejected = system.service.reject(rejected_run["id"], "Output is unsuitable")
    assert rejected["status"] == "rejected"
    assert rejected["revision_feedback"] == "Output is unsuitable"
    assert not system.worker.process_once()


def test_recover_running_run_from_cursor(system):
    requires(system, "recovery")
    run = create_run(system, "checkpoint")
    advance(system, run["id"])
    system.service.approve(run["id"])
    system.store.update_run(run["id"], status="running")
    assert system.store.recover_running_runs("replacement-worker") == [run["id"]]
    recovered = system.store.get_run(run["id"])
    assert (recovered["status"], recovered["current_step"]) == ("queued", 1)
    final = advance(system, run["id"])
    assert final["status"] == "completed"
    assert [(a["step_id"], a["attempt"]) for a in final["artifacts"]] == [
        ("first", 1), ("second", 1),
    ]
    assert len([s for s in steps(system, run["id"]) if s["step_id"] == "first"]) == 1


# ORQ-T82: the moments between saving a step and leaving it, as the operation the process did not get to do. The cursor
# moves to the next step, or stays for the review in the same operation that makes the run wait for it.
LEAVING = ("update_run", "wait_for_person")
AFTER_SAVING = {
    "clear_feedback": lambda **fields: "revision_feedback" in fields,
    "move_cursor": lambda **fields: "current_step" in fields,
}


@pytest.mark.parametrize("moment", AFTER_SAVING)
def test_a_restart_after_a_step_is_saved_does_not_repeat_it(system, moment):
    requires(system, "recovery")
    run = create_run(system)
    die_before(system, LEAVING, AFTER_SAVING[moment])
    died = system.store.get_run(run["id"])
    assert (died["status"], died["current_step"]) == ("running", 0)
    assert [(s["step_id"], s["status"]) for s in steps(system, run["id"])] == [("first", "completed")]

    final = advance(restart(system, run["id"]), run["id"])
    assert final["status"] == "completed"
    assert [(s["step_id"], s["attempt"]) for s in steps(system, run["id"])] == [("first", 1), ("second", 1)]
    assert [(a["step_id"], a["attempt"]) for a in final["artifacts"]] == [("first", 1), ("second", 1)]
    for kind in ("step_started", "step_completed"):
        assert [e["payload"]["step_id"] for e in events(final, kind)] == ["first", "second"]
    assert [row["step_id"] for row in usage(system, run["id"])] == ["first", "second"]
    assert (final["llm_calls"], final["successful_llm_calls"]) == (2, 2)


@pytest.mark.parametrize("moment", AFTER_SAVING)
def test_a_restart_after_a_step_is_saved_still_asks_for_its_review_and_its_corrections(system, moment):
    requires(system, "recovery")
    requires(system, "review")
    run = create_run(system, "checkpoint")
    die_before(system, LEAVING, AFTER_SAVING[moment])
    # Nothing is left to spend, and nothing has to be: what waits for the person is already made.
    with system.store.db.connect() as conn:
        conn.execute("UPDATE runs SET max_llm_calls=llm_calls,active_seconds=max_run_seconds+1 WHERE id=?", (run["id"],))
        conn.commit()
    peer = restart(system, run["id"])
    waiting = advance(peer, run["id"])
    assert (waiting["waiting_reason"], waiting["waiting_step"], waiting["waiting_attempt"]) == ("review", "first", 1)
    assert len(events(waiting, "checkpoint")) == 1 and len(usage(system, run["id"])) == 1

    # Sent back by the person, the same saved attempt does run again; its correction is also kept by a restart.
    peer.service.changes(run["id"], "Shorten the output")
    die_before(peer, LEAVING, AFTER_SAVING[moment])
    peer = restart(system, run["id"])
    waiting = advance(peer, run["id"])
    assert (waiting["waiting_reason"], waiting["waiting_step"], waiting["waiting_attempt"]) == ("review", "first", 2)
    assert waiting["revision_feedback"] == ""
    assert len(usage(system, run["id"])) == waiting["llm_calls"] == 2

    peer.service.approve(run["id"])
    final = advance(peer, run["id"])
    assert final["status"] == "completed"
    assert [(s["step_id"], s["attempt"]) for s in steps(system, run["id"])] == [
        ("first", 1), ("first", 2), ("second", 1)]


def test_a_restart_before_a_correction_starts_does_not_take_the_old_attempt_for_the_new_one(system):
    requires(system, "recovery")
    requires(system, "review")
    run = create_run(system, "checkpoint")
    advance(system, run["id"])
    system.service.changes(run["id"], "Shorten the output")
    die_before(system, "heartbeat")
    waiting = advance(restart(system, run["id"]), run["id"])
    assert (waiting["waiting_reason"], waiting["waiting_attempt"]) == ("review", 2)
    assert [(s["step_id"], s["attempt"]) for s in steps(system, run["id"])] == [("first", 1), ("first", 2)]


def test_a_step_is_saved_whole_or_not_at_all(system):
    """The output, its artifact and its events are one commit: nobody finds a completed step without its artifact."""
    run = create_run(system)
    with system.store.db.connect() as conn:
        conn.execute("CREATE TRIGGER no_artifacts BEFORE INSERT ON artifacts "
                     "BEGIN SELECT RAISE(ABORT, 'the disk is full'); END")
        conn.commit()
    final = advance(system, run["id"])
    assert final["status"] == "failed" and "the disk is full" in final["error"]
    assert steps(system, run["id"]) == []
    assert not events(final, "step_completed") and not events(final, "model_selected")
    assert len(usage(system, run["id"])) == 1                        # the call was made, so it is counted


@pytest.mark.parametrize("lost", [("event",), ("event", "artifact"), ("event", "artifact", "file")], ids="+".join)
@pytest.mark.parametrize("workflow_id,index", [("two_steps", 0), ("function_steps", 1)])
def test_a_step_half_saved_by_an_earlier_version_is_completed_and_not_repeated(system, workflow_id, index, lost):
    """Before ORQ-T82 the output, the file, the artifact and the event were saved one by one, in that order."""
    requires(system, "recovery")
    run = create_run(system, workflow_id)
    die_before(system, "update_run", lambda **fields: fields.get("current_step") == index + 1)
    step_id = steps(system, run["id"])[index]["step_id"]
    saved = system.store.get_run(run["id"])["artifacts"][index]
    path = system.settings.data_dir / saved["path"]
    content = path.read_text(encoding="utf-8")
    with system.store.db.connect() as conn:
        conn.execute("DELETE FROM run_events WHERE run_id=? AND event_type='step_completed' "
                     "AND json_extract(payload_json,'$.step_id')=?", (run["id"], step_id))
        if "artifact" in lost:
            conn.execute("DELETE FROM artifacts WHERE id=?", (saved["id"],))
        conn.commit()
    if "file" in lost:
        path.unlink()

    final = advance(restart(system, run["id"]), run["id"])
    assert final["status"] == "completed"
    assert [s["attempt"] for s in steps(system, run["id"])] == [1, 1]
    again = next(a for a in final["artifacts"] if a["step_id"] == step_id)
    assert {key: again[key] for key in ("attempt", "kind", "path", "data")} == {
        key: saved[key] for key in ("attempt", "kind", "path", "data")}
    assert path.read_text(encoding="utf-8") == content
    completed = [e["payload"] for e in events(final, "step_completed") if e["payload"]["step_id"] == step_id]
    assert len(completed) == 1 and completed[0]["artifact_path"] == saved["path"]
    assert completed[0].get("function") == ("core.merge_outputs" if workflow_id == "function_steps" else None)


def taken_for_dead(system, run_id, then=lambda peer: None):
    """Another process takes the run, which this one is still on, for abandoned, goes on with it and does ``then``."""
    peer = restart(system, run_id)
    advance(peer, run_id)
    then(peer)
    return peer


def left_as_it_was(system, run_id):
    """What the other process and the person did, apart from the time and the calls of the one that comes late."""
    run = system.store.get_run(run_id)
    return ({name: run[name] for name in ("status", "current_step", "waiting_reason", "waiting_step", "waiting_attempt", "error",
                                          "revision_feedback")},
            steps(system, run_id), run["artifacts"], [e for e in run["events"] if e["event_type"] != "token_usage"],
            {path.name: path.read_text(encoding="utf-8") for path in (system.settings.runs_dir / run_id).glob("*.md")
             if path.name != "00_RUN.md"})


def coming_late(system, monkeypatch, then, seen):
    """This process has the answer of the first step and sleeps; what it wakes up with says something else."""
    module = next(module for module in (sys.modules[item.__module__] for item in type(system.backend).__mro__)
                  if hasattr(module, "save_finished_step"))
    save = module.save_finished_step

    def late(store, artifacts, **saved):
        monkeypatch.setattr(module, "save_finished_step", save)
        seen["peer"] = taken_for_dead(system, saved["run_id"], then)
        seen["left"] = left_as_it_was(system, saved["run_id"])
        save(store, artifacts, **{**saved, "data": {**saved["data"], "title": "Nobody has read this"}})

    monkeypatch.setattr(module, "save_finished_step", late)


@pytest.mark.parametrize("person", ["has approved it", "has asked for a change", "is reading it"])
def test_an_answer_that_comes_late_never_replaces_the_one_that_was_saved(system, monkeypatch, person):
    """A computer that slept: its process was taken for dead, another one ended the step and a person saw that answer."""
    requires(system, "recovery")
    run, seen = create_run(system, "checkpoint"), {}
    decide = {"has approved it": lambda peer: peer.service.approve(run["id"]),
              "has asked for a change": lambda peer: peer.service.changes(run["id"], "Shorter"),
              "is reading it": lambda peer: None}[person]
    coming_late(system, monkeypatch, decide, seen)
    assert system.worker.process_once()
    assert left_as_it_was(system, run["id"]) == seen["left"]
    assert "Nobody has read this" not in json.dumps(seen["left"])
    if person == "is reading it":
        system.service.approve(run["id"])
    final = advance(seen["peer"], run["id"])
    if person == "has asked for a change":
        assert (final["waiting_reason"], final["waiting_attempt"]) == ("review", 2)
        system.service.approve(run["id"])
        final = advance(seen["peer"], run["id"])
    assert final["status"] == "completed", final["error"]


def test_an_answer_that_comes_after_the_run_was_cancelled_is_not_saved(system, monkeypatch):
    requires(system, "recovery")
    run, seen, recorded = create_run(system), {}, system.backend.usage_recorder.record

    def late(record):
        recorded(record)
        peer = restart(system, run["id"])
        assert peer.service.cancel(run["id"])["status"] == "cancelled"
        seen["left"] = left_as_it_was(system, run["id"])

    monkeypatch.setattr(system.backend.usage_recorder, "record", late)
    assert system.backend.process_run(run["id"])["status"] == "cancelled"
    assert left_as_it_was(system, run["id"]) == seen["left"] and steps(system, run["id"]) == []


def test_two_processes_that_finish_the_same_attempt_leave_the_first_one_and_only_that_one_goes_on(system):
    """A lease that was taken for expired: both end the step, and what stays is one answer and not a mix of two."""
    requires(system, "recovery")
    run, save = create_run(system), system.store.save_finished_step

    def after_the_other_one(**saved):
        system.store.save_finished_step = save
        save(**{**saved, "output_data": {**saved["output_data"], "title": "The one that came first"}})
        save(**saved)

    system.store.save_finished_step = after_the_other_one
    assert system.worker.process_once()
    left = system.store.get_run(run["id"])
    assert (left["status"], left["error"], left["current_step"]) == ("running", "", 0)       # the other process has it
    assert [(a["step_id"], a["attempt"], a["data"]["title"]) for a in left["artifacts"]] == [("first", 1, "The one that came first")]
    assert len(events(left, "step_completed")) == 1
    final = advance(restart(system, run["id"]), run["id"])
    assert final["status"] == "completed", final["error"]
    assert [(a["step_id"], a["attempt"]) for a in final["artifacts"]] == [("first", 1), ("second", 1)]
    assert system.store.latest_step_output(run["id"], "first") == final["artifacts"][0]["data"]
    assert final["artifacts"][0]["data"]["title"] == "The one that came first"


@pytest.mark.parametrize("wait", ["review", "human_step", "budget"])
def test_a_process_that_comes_late_never_makes_the_run_wait_again_for_what_a_person_decided(system, wait):
    requires(system, "recovery")
    requires(system, "human_steps")
    if wait == "human_step":
        run = create_run(system, "human_step", step_modes={"human": ExecutionMode.HUMAN_GUIDED})
    else:
        run = create_run(system, "checkpoint" if wait == "review" else "two_steps")
    if wait == "budget":
        with system.store.db.connect() as conn:
            conn.execute("UPDATE runs SET max_llm_calls=1 WHERE id=?", (run["id"],))
            conn.commit()
    data = system.adapter.generate_structured(
        spec=None, prompt="", output_schema=OUTPUT_SCHEMAS["ContentOutput"]).parsed.model_dump(mode="json")
    decide = (lambda peer: peer.service.human_submit(run["id"], HumanStepSubmission(raw_response=json.dumps(data)))
              if wait == "human_step" else peer.service.approve(run["id"]))
    real, seen = system.store.wait_for_person, {}

    def late(*args, **fields):
        system.store.wait_for_person = real
        seen["peer"] = taken_for_dead(system, run["id"], decide)
        seen["left"] = left_as_it_was(system, run["id"])
        return real(*args, **fields)

    system.store.wait_for_person = late
    assert system.backend.process_run(run["id"])["status"] == seen["left"][0]["status"]      # and it is not an error
    assert seen["left"][0]["status"] == ("completed" if wait == "budget" else "queued")
    assert left_as_it_was(system, run["id"]) == seen["left"]
    assert system.store.pending_human_step(run["id"]) is None
    if wait != "budget":
        assert advance(seen["peer"], run["id"])["status"] == "completed"


def test_an_artifact_that_is_replaced_has_to_be_approved_again(system):
    run, text = create_run(system, "checkpoint"), {"title": "Another text"}
    [reviewed] = advance(system, run["id"])["artifacts"]
    system.service.approve(run["id"])
    assert system.store.get_run(run["id"])["artifacts"][0]["approved"] == 1
    with system.store.db.tx() as conn:
        same = system.store._put_artifact(conn, run["id"], reviewed["step_id"], reviewed["attempt"], reviewed["kind"], "b.md", text)
    [kept] = system.store.get_run(run["id"])["artifacts"]
    assert (same, kept["id"], kept["data"], kept["path"], kept["approved"]) == (reviewed["id"], reviewed["id"], text, "b.md", 0)


def test_a_restart_does_not_need_to_write_again_a_file_that_is_right(system):
    requires(system, "recovery")
    run = create_run(system)
    die_before(system, "update_run", AFTER_SAVING["move_cursor"])
    [path] = (system.settings.runs_dir / run["id"]).glob("01_first_attempt1.md")
    path.chmod(stat.S_IREAD)                              # or open in a program that does not let others write
    try:
        final = advance(restart(system, run["id"]), run["id"])
    finally:
        path.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert final["status"] == "completed", final["error"]


def test_the_runs_may_live_outside_the_data_folder(system, tmp_path):
    """``MULTIAGENT_RUNS_DIR`` may point anywhere: the paths that are shown say where a file is without a full path."""
    requires(system, "human_steps")
    system.settings.runs_dir = tmp_path / "somewhere else"
    run = create_run(system, "human_step", step_modes={"human": ExecutionMode.HUMAN_GUIDED})
    waiting = advance(system, run["id"])
    assert waiting["waiting_reason"] == "execute_step", waiting["error"]
    data = system.adapter.generate_structured(
        spec=None, prompt="", output_schema=OUTPUT_SCHEMAS["ContentOutput"]).parsed.model_dump(mode="json")
    with pytest.raises(HumanSubmissionError, match="does not satisfy"):
        system.service.human_submit(run["id"], HumanStepSubmission(raw_response="no json at all"))
    system.service.human_submit(run["id"], HumanStepSubmission(raw_response=json.dumps(data)))
    final = advance(system, run["id"])
    assert final["status"] == "completed", final["error"]
    shown = [a["path"] for a in final["artifacts"]] + [
        e["payload"][key] for e in final["events"] for key in ("prompt_path", "raw_path", "artifact_path") if key in e["payload"]]
    assert len(shown) == 7 and all((system.settings.runs_dir / path).is_file() for path in shown), shown


def _cancel_after(system, target, name, run_id, when=lambda *args, **fields: True):
    """The person presses Cancel right after ``target.name`` returns, while the run is still executing."""
    real = getattr(target, name)

    def then_cancelled(*args, **fields):
        result = real(*args, **fields)
        if when(*args, **fields) and not system.store.get_run(run_id)["cancel_requested"]:
            assert system.service.cancel(run_id)["status"] == "running"
        return result

    setattr(target, name, then_cancelled)


@pytest.mark.parametrize("wait", ["review", "human_step", "budget"])
def test_a_cancel_just_before_the_run_waits_for_a_person_ends_it_cancelled(system, wait):
    """Without this the run waits with the cancel already asked for: nobody can approve it and it never ends."""
    requires(system, "cancellation")
    if wait == "review":
        run = create_run(system, "checkpoint")
        _cancel_after(system, system.store, "update_run", run["id"], lambda *args, **fields: "revision_feedback" in fields)
    elif wait == "human_step":
        requires(system, "human_steps")
        run = create_run(system, "human_step", step_modes={"human": ExecutionMode.HUMAN_GUIDED})
        _cancel_after(system, system.backend.artifacts, "write_human_request", run["id"])
    else:
        run = create_run(system)
        with system.store.db.connect() as conn:
            conn.execute("UPDATE runs SET max_llm_calls=1 WHERE id=?", (run["id"],))
            conn.commit()
        _cancel_after(system, system.store, "review_artifact", run["id"])
    final = advance(system, run["id"])
    assert (final["status"], final["waiting_reason"], final["waiting_step"]) == ("cancelled", "", "")
    assert len(events(final, "workflow_cancelled")) == 1
    assert not [kind for kind in event_types(final) if kind in ("checkpoint", "human_step_requested", "budget_exhausted")]
    assert system.store.pending_human_step(run["id"]) is None


@pytest.mark.parametrize("workflow_id,event", [("checkpoint", "checkpoint"), ("human_step", "human_step_requested")])
def test_a_wait_for_a_person_is_saved_with_its_request_and_its_event_or_not_at_all(system, workflow_id, event):
    requires(system, "human_steps")
    run = create_run(system, workflow_id, **(
        {"step_modes": {"human": ExecutionMode.HUMAN_GUIDED}} if workflow_id == "human_step" else {}))
    with system.store.db.connect() as conn:
        conn.execute("CREATE TRIGGER no_event BEFORE INSERT ON run_events WHEN NEW.event_type='" + event + "' "
                     "BEGIN SELECT RAISE(ABORT, 'the disk is full'); END")
        conn.commit()
    final = advance(system, run["id"])
    assert (final["status"], final["waiting_reason"]) == ("failed", "") and "the disk is full" in final["error"]
    assert system.store.pending_human_step(run["id"]) is None


@pytest.mark.parametrize("workflow_id,event", [("checkpoint", "checkpoint"), ("human_step", "human_step_requested")])
def test_who_listens_to_the_events_hears_that_the_run_waits_once_it_does(system, workflow_id, event):
    requires(system, "human_steps")
    heard = []
    system.store.db.event_listeners.append(lambda run_id, kind, payload, event_id: heard.append(
        (kind, system.store.get_run(run_id)["status"])) if kind == event else None)
    run = create_run(system, workflow_id, **(
        {"step_modes": {"human": ExecutionMode.HUMAN_GUIDED}} if workflow_id == "human_step" else {}))
    advance(system, run["id"])
    assert heard == [(event, "waiting_human")]


def test_a_file_left_by_an_attempt_that_was_not_saved_is_replaced(system):
    requires(system, "recovery")
    run = create_run(system)
    die_before(system, "save_finished_step")
    assert steps(system, run["id"]) == []
    left = next((system.settings.runs_dir / run["id"]).glob("01_first_attempt1.md"))
    left.write_text("what another answer of the model said", encoding="utf-8")
    final = advance(restart(system, run["id"]), run["id"])
    assert final["status"] == "completed" and [s["attempt"] for s in steps(system, run["id"])] == [1, 1]
    assert json.dumps(final["artifacts"][0]["data"], ensure_ascii=False, indent=2) in left.read_text(encoding="utf-8")


def test_two_workers_execute_queued_runs_once(system):
    run_ids = [create_run(system)["id"] for _ in range(4)]
    peer = open_peer(system)
    system.gate.hold_all()
    worker_a = LocalWorker(
        system.store, system.backend, poll_seconds=0.03, concurrency=1, shutdown_wait_seconds=10,
    )
    worker_b = LocalWorker(
        peer.store, peer.backend, poll_seconds=0.03, concurrency=1, shutdown_wait_seconds=10,
    )
    try:
        worker_a.start()
        worker_b.start()
        held = system.gate.wait_count(2)
        assert len(set(held)) == 2
        assert {system.store.get_run(rid)["worker_id"] for rid in held} == {
            worker_a.worker_id, worker_b.worker_id,
        }
        remaining = [rid for rid in run_ids if rid not in held]
        assert all(system.store.get_run(rid)["status"] == "queued" for rid in remaining)

        system.gate.release_all()
        wait_until(
            lambda: all(system.store.get_run(rid)["status"] == "completed" for rid in run_ids),
            message="Not all queued runs completed across two workers",
        )
    finally:
        stop_workers(system, worker_a, worker_b)

    for rid in run_ids:
        final = system.store.get_run(rid)
        assert final["status"] == "completed"
        assert len(events(final, "run_started")) == 1
        assert len(events(final, "workflow_completed")) == 1
        assert [(e["payload"]["step_id"], e["payload"]["attempt"]) for e in events(final, "step_started")] == [
            ("first", 1), ("second", 1),
        ]
        assert [(s["step_id"], s["status"]) for s in steps(system, rid)] == [
            ("first", "completed"), ("second", "completed"),
        ]


def test_expired_lease_recovered_while_live_run_survives(system):
    requires(system, "recovery")
    now_real = datetime.now(timezone.utc)
    t_start = now_real - timedelta(seconds=15)
    t_renew = now_real - timedelta(seconds=10)
    dead_hb = now_real - timedelta(seconds=65)
    lease_seconds = 60
    clock_a = [t_start]

    dead = create_run(system)
    system.store.update_run(
        dead["id"], status="running", worker_id="crashed-worker", heartbeat_at=dead_hb.isoformat(),
    )
    live = create_run(system)
    system.gate.hold(live["id"])

    worker_a = LocalWorker(
        system.store, system.backend, poll_seconds=0.03, concurrency=1,
        lease_seconds=lease_seconds, shutdown_wait_seconds=10,
        clock=lambda: clock_a[0].isoformat(),
    )
    peer = open_peer(system)
    worker_b = LocalWorker(
        peer.store, peer.backend, poll_seconds=0.03, concurrency=1,
        lease_seconds=lease_seconds, shutdown_wait_seconds=10,
        clock=lambda: now_real.isoformat(),
    )
    try:
        worker_a.start()
        system.gate.wait_entered(live["id"])
        clock_a[0] = t_renew
        wait_until(
            lambda: system.store.get_run(live["id"])["heartbeat_at"] == t_renew.isoformat(),
            message="Live worker did not renew lease",
        )
        assert system.store.get_run(dead["id"])["status"] == "running"

        worker_b.start()
        wait_until(
            lambda: peer.store.get_run(dead["id"])["status"] == "completed",
            message="Expired run was not recovered and completed by peer worker",
        )
        live_mid = peer.store.get_run(live["id"])
        assert live_mid["status"] == "running"
        assert live_mid["worker_id"] == worker_a.worker_id
        assert not events(live_mid, "run_interrupted")

        system.gate.release(live["id"])
        wait_until(
            lambda: system.store.get_run(live["id"])["status"] == "completed",
            message="Live run did not complete after release",
        )
    finally:
        stop_workers(system, worker_a, worker_b)

    dead_final = system.store.get_run(dead["id"])
    assert dead_final["status"] == "completed"
    assert len(events(dead_final, "run_interrupted")) == 1
    assert events(dead_final, "run_interrupted")[0]["payload"]["previous_worker_id"] == "crashed-worker"
    assert len(events(dead_final, "run_recovered")) == 1
    assert len(events(dead_final, "run_started")) == 1
    assert [(s["step_id"], s["status"]) for s in steps(system, dead["id"])] == [
        ("first", "completed"), ("second", "completed"),
    ]

    live_final = system.store.get_run(live["id"])
    assert live_final["status"] == "completed"
    assert not events(live_final, "run_interrupted")
    assert not events(live_final, "run_recovered")
    assert len(events(live_final, "run_started")) == 1
    assert [(s["step_id"], s["status"]) for s in steps(system, live["id"])] == [
        ("first", "completed"), ("second", "completed"),
    ]


def test_max_active_per_project_serializes_same_project_and_allows_other_project(system):
    alpha_1 = create_run(system, project_name="Alpha")
    alpha_2 = create_run(system, project_name="Alpha")
    beta = create_run(system, project_name="Beta")
    alpha_ids = {alpha_1["id"], alpha_2["id"]}
    system.gate.hold(alpha_1["id"], alpha_2["id"], beta["id"])

    peer = open_peer(system)
    worker_a = LocalWorker(
        system.store, system.backend, poll_seconds=0.03, concurrency=2,
        max_active_per_project=1, shutdown_wait_seconds=10,
    )
    worker_b = LocalWorker(
        peer.store, peer.backend, poll_seconds=0.03, concurrency=2,
        max_active_per_project=1, shutdown_wait_seconds=10,
    )
    try:
        worker_a.start()
        worker_b.start()
        system.gate.wait_entered(beta["id"])
        entered = system.gate.wait_count(2)
        active_alphas = [rid for rid in entered if rid in alpha_ids]
        assert len(active_alphas) == 1
        alpha_first = active_alphas[0]
        alpha_second = next(rid for rid in alpha_ids if rid != alpha_first)

        assert system.store.get_run(beta["id"])["status"] == "running"
        assert system.store.get_run(alpha_first)["status"] == "running"
        waiting = system.store.get_run(alpha_second)
        assert waiting["status"] == "queued"
        assert waiting["worker_id"] in ("", None)
        assert not events(waiting, "run_started")

        system.gate.release(alpha_first)
        wait_until(
            lambda: system.store.get_run(alpha_first)["status"] == "completed",
            message="First Alpha run did not complete",
        )
        system.gate.wait_entered(alpha_second)
        assert system.store.get_run(beta["id"])["status"] == "running"

        system.gate.release(beta["id"], alpha_second)
        wait_until(
            lambda: all(
                system.store.get_run(rid)["status"] == "completed"
                for rid in (alpha_1["id"], alpha_2["id"], beta["id"])
            ),
            message="Not all project runs completed",
        )
    finally:
        stop_workers(system, worker_a, worker_b)

    # The engine marks a run completed in one commit and only then logs ``workflow_completed``
    # (workflow_engine.py:877-878, mock.py:483-490). The slot is freed by the status change, so the
    # other worker may claim the waiting Alpha before ``workflow_completed`` reaches the gate's
    # list. What the product orders is the first Alpha's last step event, which its thread logs
    # before it sets the status, and the claim of the waiting Alpha only follows that status.
    recorded = system.gate.recorded_events()
    idx_first_last_step = next(
        i for i, (rid, kind, payload) in enumerate(recorded)
        if rid == alpha_first and kind == "step_completed" and payload.get("step_id") == "second"
    )
    idx_second_start = next(
        i for i, (rid, kind, _) in enumerate(recorded)
        if rid == alpha_second and kind == "run_started"
    )
    idx_beta_start = next(
        i for i, (rid, kind, _) in enumerate(recorded)
        if rid == beta["id"] and kind == "run_started"
    )
    assert idx_beta_start < idx_first_last_step < idx_second_start
    for rid in (alpha_1["id"], alpha_2["id"], beta["id"]):
        final = system.store.get_run(rid)
        assert final["status"] == "completed"
        assert len(events(final, "run_started")) == 1


def test_cancel_one_run_while_another_runs_concurrently(system):
    requires(system, "cancellation")
    to_cancel = create_run(system)
    to_complete = create_run(system)
    system.gate.hold(to_cancel["id"], to_complete["id"])

    worker = LocalWorker(
        system.store, system.backend, poll_seconds=0.03, concurrency=2, shutdown_wait_seconds=10,
    )
    try:
        worker.start()
        system.gate.wait_entered(to_cancel["id"])
        system.gate.wait_entered(to_complete["id"])
        assert system.store.get_run(to_cancel["id"])["status"] == "running"
        assert system.store.get_run(to_complete["id"])["status"] == "running"

        system.service.cancel(to_cancel["id"])
        system.gate.release(to_cancel["id"], to_complete["id"])
        wait_until(
            lambda: (
                system.store.get_run(to_cancel["id"])["status"] == "cancelled"
                and system.store.get_run(to_complete["id"])["status"] == "completed"
            ),
            message="Concurrent cancel and completion did not settle",
        )
    finally:
        stop_workers(system, worker)

    cancelled = system.store.get_run(to_cancel["id"])
    assert cancelled["status"] == "cancelled"
    assert len(events(cancelled, "workflow_cancelled")) == 1
    assert [e["payload"]["step_id"] for e in events(cancelled, "step_started")] == ["first"]
    assert not any(a["step_id"] == "second" for a in cancelled["artifacts"])

    completed = system.store.get_run(to_complete["id"])
    assert completed["status"] == "completed"
    assert len(events(completed, "workflow_completed")) == 1
    assert [(s["step_id"], s["status"]) for s in steps(system, to_complete["id"])] == [
        ("first", "completed"), ("second", "completed"),
    ]
