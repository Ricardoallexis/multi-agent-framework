# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T20d (server): models the catalog does not list. A person may type one, it is marked «unverified», and real runs
confirm it for an app version or hide it.

Fake adapters only: nothing is launched and no real app starts. ``launch`` is replaced by a scripted answer, so the tests
choose the status, the session, the failure class and the error text of each attempt.
"""
from __future__ import annotations

import json
import uuid

import pytest

from multiagent.executors import effort_levels
from multiagent.executors.contract import FailureKind, RunStatus
from multiagent.executors.selection import select_for_handoff
from multiagent.routing.executor_capabilities import ExecutorDescriptor
from multiagent.services import ServiceError
from test_effort_observed import MARK, make_world, option, record_help, run, set_version

MODEL_EVENT = effort_levels.MODEL_EVENT
FIVE_KEYS = {"executor_id", "model", "version", "outcome", "at"}
PERSON = "user:operator"


# --------------------------------------------------------------------------- the pure function

def _seen(model, outcome, version="1.0"):
    return {"model": model, "version": version, "outcome": outcome}


def test_the_catalog_models_are_checked_and_with_no_records_nothing_else_appears():
    view = effort_levels.effective_models(["a", "b"], [], version="1.0")
    assert view.models == ("a", "b") and view.refused == ()
    assert dict(view.states) == {"a": "checked", "b": "checked"}


def test_a_typed_model_is_unverified_and_an_acceptance_of_this_version_checks_it():
    typed = effort_levels.effective_models(["a"], [_seen("x", "typed")], version="1.0")
    assert typed.models == ("a", "x") and dict(typed.states) == {"a": "checked", "x": "unverified"}
    accepted = effort_levels.effective_models(["a"], [_seen("x", "typed"), _seen("x", "accepted")], version="1.0")
    assert dict(accepted.states) == {"a": "checked", "x": "checked"}


def test_an_acceptance_of_another_version_does_not_check_it_for_this_one():
    seen = [_seen("x", "typed", "1.0"), _seen("x", "accepted", "1.0")]
    newer = effort_levels.effective_models(["a"], seen, version="2.0")
    assert dict(newer.states) == {"a": "checked", "x": "unverified"}


def test_a_refusal_hides_the_model_only_in_the_version_that_refused_it():
    seen = [_seen("x", "typed", "1.0"), _seen("x", "refused", "1.0")]
    same = effort_levels.effective_models(["a"], seen, version="1.0")
    assert same.models == ("a",) and same.refused == ("x",) and "x" not in same.states
    newer = effort_levels.effective_models(["a"], seen, version="1.1")
    assert newer.models == ("a", "x") and newer.refused == () and newer.states["x"] == "unverified"


def test_the_latest_word_of_the_version_wins_and_typing_again_does_not_undo_it():
    one = effort_levels.effective_models([], [_seen("x", "refused"), _seen("x", "accepted")], version="1.0")
    two = effort_levels.effective_models([], [_seen("x", "accepted"), _seen("x", "refused")], version="1.0")
    three = effort_levels.effective_models([], [_seen("x", "accepted"), _seen("x", "typed")], version="1.0")
    assert dict(one.states) == {"x": "checked"} and one.refused == ()
    assert two.models == () and two.refused == ("x",)
    assert dict(three.states) == {"x": "checked"}


def test_a_catalog_model_is_never_changed_by_a_record():
    view = effort_levels.effective_models(["a"], [_seen("a", "refused")], version="1.0")
    assert view.models == ("a",) and view.refused == () and dict(view.states) == {"a": "checked"}


def test_only_the_ten_most_recent_unverified_models_are_offered_newest_first():
    seen = [_seen(f"m{number}", "typed") for number in range(12)]
    view = effort_levels.effective_models(["a"], seen, version="1.0")
    assert view.models == ("a", *[f"m{number}" for number in range(11, 1, -1)])
    assert sum(1 for state in view.states.values() if state == "unverified") == 10
    again = effort_levels.effective_models(["a"], [*seen, _seen("m0", "typed")], version="1.0")
    assert again.models[1] == "m0" and "m2" not in again.models


def test_the_shape_of_a_model_name():
    for good in ("model-x", "gpt-6.1-sol", "vendor/model:7b@q4+x", "A" * 80):
        assert effort_levels.valid_model_shape(good), good
    for bad in ("", "two words", "a..b", "A" * 81, "-lead", ".lead", "semi;colon", "new\nline", None, 7):
        assert not effort_levels.valid_model_shape(bad), bad


def test_the_refusal_rule_needs_the_model_as_a_word_and_the_word_model():
    assert effort_levels.model_refusal_in_text("Error: model 'model-x' is not available", "model-x")
    assert effort_levels.model_refusal_in_text("MODEL-X: unknown MODEL", "model-x")
    assert not effort_levels.model_refusal_in_text("Error: model 'model-xl' is not available", "model-x")
    assert not effort_levels.model_refusal_in_text("model-x failed", "model-x")
    assert not effort_levels.model_refusal_in_text("the model failed", "model-x")
    assert not effort_levels.model_refusal_in_text(None, "model-x")


# --------------------------------------------------------------------------- the service

def observed_models(world):
    with world.services.tasks.store.db.connect() as conn:
        rows = conn.execute("SELECT ref, task_id, group_id, payload_json FROM team_events WHERE type=? ORDER BY seq",
                            (MODEL_EVENT,)).fetchall()
    return [{"ref": ref, "task_id": task_id, "group_id": group_id, "payload": json.loads(payload)}
            for ref, task_id, group_id, payload in rows]


def outcomes(world):
    return [(item["payload"]["model"], item["payload"]["outcome"]) for item in observed_models(world)]


def type_model(world, task="T1", model="model-x", **kwargs):
    return run(world, task, model=model, actor=PERSON, **kwargs)


def refuse_model(world, task="T1", model="model-x", text=None, **kwargs):
    world.adapter.script = {"status": RunStatus.FAILED, "session": None, "failure_kind": FailureKind.OTHER,
                            "stderr": text or f"error: model '{model}' is not available"}
    try:
        return type_model(world, task, model=model, **kwargs)
    finally:
        world.adapter.script = {}


def test_a_person_may_type_a_model_the_catalog_lacks_and_it_is_recorded_as_typed(tmp_path):
    world = make_world(tmp_path)

    out = type_model(world)

    assert out["outcome"] == "submitted" and out["model"] == "model-x"
    assert world.adapter.requests[-1].model == "model-x"
    first, = [item for item in observed_models(world) if item["payload"]["outcome"] == "typed"]
    assert first["ref"] == "fake_cli" and first["task_id"] == "" and first["group_id"] == ""
    assert set(first["payload"]) == FIVE_KEYS
    assert first["payload"]["model"] == "model-x" and first["payload"]["version"] == "1.0"
    assert first["payload"]["executor_id"] == "fake_cli"


@pytest.mark.parametrize("actor", ["agent:helper", "system:watcher", "executor:fake_cli", None])
def test_a_model_the_catalog_lacks_named_by_anything_but_a_person_is_refused(tmp_path, actor):
    world = make_world(tmp_path)

    with pytest.raises(ServiceError) as caught:
        run(world, model="model-x", actor=actor)

    assert caught.value.status == 409 and caught.value.details["reason"] == "model_not_supported"
    assert "refused_in_version" not in caught.value.details
    assert world.adapter.requests == [] and observed_models(world) == []
    assert world.services.tasks.get_task("T1")["state"] == "open"


@pytest.mark.parametrize("model", ["two words", "a..b", "x" * 81, "bad;name"])
def test_a_model_with_a_bad_shape_is_refused_even_from_a_person(tmp_path, model):
    world = make_world(tmp_path)
    with pytest.raises(ServiceError) as caught:
        run(world, model=model, actor=PERSON)
    assert caught.value.status == 409 and caught.value.details["reason"] == "model_not_supported"
    assert world.adapter.requests == [] and observed_models(world) == []


def test_a_catalog_model_records_nothing_and_still_passes_for_everyone(tmp_path):
    world = make_world(tmp_path)
    assert run(world, "T1", model="fake-small", actor="agent:helper")["outcome"] == "submitted"
    assert type_model(world, "T2", model="fake-big")["outcome"] == "submitted"
    assert observed_models(world) == []


def test_the_profile_never_picks_a_model_that_is_not_checked(tmp_path):
    world = make_world(tmp_path)
    type_model(world)                                         # typed, then accepted in this version
    row = option(world)
    assert row["model_states"]["model-x"] == "checked"
    set_version(world, "2.0")                                 # a newer app: «not checked yet» again
    assert option(world)["model_states"]["model-x"] == "unverified"

    for number, step in enumerate(("work", "review", "work", "review"), start=2):
        out = run(world, f"T{number}", profile_id="auto", step_kind=step)
        assert out["model"] in ("fake-small", "fake-big"), out["model"]
        assert out["selection"]["model_source"] == "profile"


def test_a_handoff_never_picks_a_model_that_is_not_in_the_catalog(tmp_path):
    """Criterion 4 (the handoff half): the same selection.py reads only the catalog, whatever the app has seen of a model."""
    world = make_world(tmp_path)
    service = world.services.executors
    descriptor = service.registry.snapshot()["fake_cli"]
    adapter = service.registry.resolve("fake_cli")
    catalog_level = service._level_of()
    cheapest = lambda model: "T1" if model == "model-x" else catalog_level(model)   # even a model that would rank first

    def picks():
        found = set()
        for recorded in (None, "model-x", "fake-big"):
            for ceiling in (None, "T1", "T2", "T3"):
                found.add(select_for_handoff("fake_cli", descriptor, adapter, recorded_model=recorded,
                                             ceiling_level=ceiling, level_of=cheapest).model)
        return found

    type_model(world)                                         # typed, then accepted in version 1.0: «checked» for the page
    assert option(world)["model_states"]["model-x"] == "checked"
    assert picks() <= {None, "fake-small", "fake-big"}
    set_version(world, "2.0")                                 # a newer app: «not checked yet»
    assert option(world)["model_states"]["model-x"] == "unverified"
    assert picks() <= {None, "fake-small", "fake-big"}


def test_an_attempt_with_a_session_checks_the_model_for_that_version_only(tmp_path):
    world = make_world(tmp_path)

    type_model(world)

    assert outcomes(world) == [("model-x", "typed"), ("model-x", "accepted")]
    row = option(world)
    assert row["models"] == ["fake-big", "fake-small", "model-x"]
    assert row["model_states"] == {"fake-big": "checked", "fake-small": "checked", "model-x": "checked"}
    assert row["model_refused"] == []
    set_version(world, "2.0")
    newer = option(world)
    assert newer["model_states"]["model-x"] == "unverified" and "model-x" in newer["models"]


def test_the_same_acceptance_is_not_written_twice_but_typing_is_written_each_time(tmp_path):
    world = make_world(tmp_path)
    type_model(world, "T1")
    type_model(world, "T2")
    assert outcomes(world) == [("model-x", "typed"), ("model-x", "accepted"), ("model-x", "typed")]


def test_a_failure_that_names_the_model_records_a_refusal_for_that_version(tmp_path):
    world = make_world(tmp_path)

    out = refuse_model(world)

    assert out["outcome"] == "failed"
    assert outcomes(world) == [("model-x", "typed"), ("model-x", "refused")]
    row = option(world)
    assert "model-x" not in row["models"] and "model-x" not in row["model_states"]
    assert row["model_refused"] == ["model-x"]
    with pytest.raises(ServiceError) as caught:
        type_model(world, "T2")
    assert caught.value.status == 409 and caught.value.details["reason"] == "model_not_supported"
    assert caught.value.details["refused_in_version"] == "1.0"
    assert world.services.tasks.get_task("T2")["state"] == "open"
    # Another version forgets the refusal: the model is «not checked yet» and can be typed again.
    set_version(world, "2.0")
    again = option(world)
    assert again["model_refused"] == [] and again["model_states"]["model-x"] == "unverified"
    assert type_model(world, "T3")["outcome"] == "submitted"


def test_a_refusal_is_not_written_twice(tmp_path):
    world = make_world(tmp_path)
    refuse_model(world)
    set_version(world, "2.0")
    refuse_model(world, "T2")
    assert outcomes(world).count(("model-x", "refused")) == 2        # once per version


def test_an_effort_refusal_is_not_taken_for_a_model_refusal(tmp_path):
    world = make_world(tmp_path, levels=("low", "medium", "xhigh"))
    world.adapter.script = {"status": RunStatus.FAILED, "session": None, "failure_kind": FailureKind.OTHER,
                            "stderr": "error: reasoning effort 'xhigh' is not supported by model model-x"}
    type_model(world, effort="xhigh")
    assert ("model-x", "refused") not in outcomes(world)
    with world.services.tasks.store.db.connect() as conn:
        kinds = [row[0] for row in conn.execute("SELECT type FROM team_events")]
    assert "executor.effort_observed" in kinds


@pytest.mark.parametrize("script", [
    {"status": RunStatus.QUOTA_EXHAUSTED, "session": None, "failure_kind": FailureKind.PLAN_LIMIT,
     "stderr": "usage limit: model model-x"},
    {"status": RunStatus.TIMEOUT, "session": None, "stderr": "model model-x timed out"},
    {"status": RunStatus.CANCELLED, "session": None, "stderr": "model model-x cancelled"},
    {"status": RunStatus.FAILED, "session": None, "failure_kind": FailureKind.PERMISSION_DENIED,
     "stderr": "model model-x permission denied"},
    {"status": RunStatus.FAILED, "session": None, "failure_kind": FailureKind.AUTHENTICATION,
     "stderr": "model model-x: not signed in"},
    {"status": RunStatus.FAILED, "session": None, "failure_kind": FailureKind.BLOCKED_OPEN_SESSION,
     "stderr": "model model-x: the session is open"},
    {"status": RunStatus.FAILED, "session": None, "failure_kind": None, "stderr": "something else broke"},
    {"status": RunStatus.FAILED, "session": None, "failure_kind": None, "stderr": "model other-model is gone"},
    {"status": RunStatus.QUOTA_EXHAUSTED, "session": str(uuid.uuid4()), "failure_kind": FailureKind.RATE_LIMITED,
     "stderr": "slow down"},
])
def test_failures_that_are_not_a_model_refusal_write_nothing_after_the_typing(tmp_path, script):
    world = make_world(tmp_path)
    world.adapter.script = script

    type_model(world)

    assert outcomes(world) == [("model-x", "typed")]


def test_a_catalog_model_that_fails_with_its_name_is_not_recorded(tmp_path):
    world = make_world(tmp_path)
    world.adapter.script = {"status": RunStatus.FAILED, "session": None, "failure_kind": FailureKind.OTHER,
                            "stderr": "error: model 'fake-small' is not available"}
    run(world, model="fake-small", actor=PERSON)
    world.adapter.script = {}
    run(world, "T2", model="fake-small", actor=PERSON)
    assert observed_models(world) == []


def test_no_model_event_holds_text_of_the_task_or_the_output(tmp_path):
    world = make_world(tmp_path)
    refuse_model(world, text=f"error: model 'model-x' is not available {MARK}")
    type_model(world, "T2", model="model-y")

    items = observed_models(world)
    assert len(items) >= 4
    for item in items:
        assert set(item["payload"]) == FIVE_KEYS
        assert MARK not in json.dumps(item["payload"]) and MARK not in json.dumps(item)
        assert item["task_id"] == "" and item["group_id"] == ""
    assert len(json.dumps(items[0]["payload"]).encode()) < 400


def test_a_long_model_is_cut_in_the_record(tmp_path):
    world = make_world(tmp_path)
    service = world.services.executors
    service._observe_model("fake_cli", "m" * 300, "typed")
    (item,) = observed_models(world)
    assert item["payload"]["model"] == "m" * effort_levels.MAX_OBSERVED_TEXT


def test_the_composer_offers_at_most_ten_unverified_models_newest_first(tmp_path):
    world = make_world(tmp_path, tasks=14)
    for number in range(12):
        world.adapter.script = {"status": RunStatus.FAILED, "session": None, "failure_kind": FailureKind.OTHER,
                                "stderr": "something else broke"}
        type_model(world, f"T{number + 1}", model=f"m{number:02d}")

    row = option(world)

    unverified = [name for name, state in row["model_states"].items() if state == "unverified"]
    assert len(unverified) == 10
    assert row["models"][2:] == [f"m{number:02d}" for number in range(11, 1, -1)]


def test_with_no_records_the_options_are_what_they_were(tmp_path):
    world = make_world(tmp_path)
    row = option(world)
    assert row["models"] == ["fake-big", "fake-small"]
    assert row["efforts"] == ["low", "medium"]
    assert row["model_states"] == {"fake-big": "checked", "fake-small": "checked"}
    assert row["model_refused"] == []
    assert row["available"] is True or row["available"] is False


def test_a_restart_learns_again_from_the_stored_events(tmp_path):
    world = make_world(tmp_path)
    type_model(world, "T1")
    refuse_model(world, "T2", model="model-y")
    before = option(world)

    world.services.executors._effort_ledger = type(world.services.executors._effort_ledger)()

    after = option(world)
    assert after["model_states"] == before["model_states"] == {
        "fake-big": "checked", "fake-small": "checked", "model-x": "checked"}
    assert after["model_refused"] == before["model_refused"] == ["model-y"]


def test_a_malformed_stored_record_is_ignored(tmp_path):
    world = make_world(tmp_path)
    store = world.services.tasks.store
    with store.transaction() as conn:
        for payload in ({"executor_id": "fake_cli", "model": 7, "version": "1.0", "outcome": "typed", "at": "x"},
                        {"executor_id": "fake_cli", "model": "ok", "version": "1.0", "outcome": "weird", "at": "x"},
                        {"executor_id": "other", "model": "ok2", "version": "1.0", "outcome": "typed", "at": "x"}):
            store.append_event(conn, MODEL_EVENT, actor="system:test", ref="fake_cli", cause="test", payload=payload)
    assert option(world)["models"] == ["fake-big", "fake-small"]


def test_the_effort_view_of_a_typed_model_is_the_same_as_any_other(tmp_path):
    world = make_world(tmp_path)
    record_help(world, ["xhigh"])
    assert type_model(world, effort="xhigh")["effort"] == "xhigh"
    with pytest.raises(ServiceError) as caught:
        type_model(world, "T2", effort="turbo")
    assert caught.value.details["reason"] == "effort_not_supported"


def test_a_resume_with_a_typed_model_follows_the_same_rule(tmp_path):
    world = make_world(tmp_path)
    world.adapter.script = {"status": RunStatus.FAILED, "session": str(uuid.uuid4()),
                            "failure_kind": None, "stderr": "stopped half way"}
    type_model(world)                                         # the task is paused with a stored session
    world.adapter.script = {}
    service = world.services.executors
    with pytest.raises(ServiceError) as caught:
        service.resume_task("T1", model="model-z", actor="agent:helper")
    assert caught.value.details["reason"] == "model_not_supported"
    out = service.resume_task("T1", model="model-z", actor=PERSON)
    assert out["model"] == "model-z"
    assert ("model-z", "typed") in outcomes(world)


def test_the_drift_check_uses_the_same_models(tmp_path):
    world = make_world(tmp_path)
    type_model(world)
    service = world.services.executors
    descriptor = world.services.assignment.registry.snapshot()["fake_cli"]
    assert isinstance(descriptor, ExecutorDescriptor)
    assert "model-x" in service._model_evidence("fake_cli", descriptor).values
    refuse_model(world, "T2", model="model-q")
    assert "model-q" not in service._model_evidence("fake_cli", descriptor).values
