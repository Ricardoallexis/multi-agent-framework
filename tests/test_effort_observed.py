# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T20b (server): «sin comprobar» levels, and each real run confirming or discarding a level for its model.

Fake adapters only: nothing is launched and no real app starts. ``launch`` is replaced by a scripted answer, so the
tests choose the status, the session, the failure class and the error text of each attempt.
"""
from __future__ import annotations

import json
import sys
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from multiagent.catalog import ModelSpec
from multiagent.config import Settings
from multiagent.executors import effort_levels
from multiagent.executors.contract import CommandRecord, ExecutorRunResult, FailureKind, RunStatus
from multiagent.executors.registry import ExecutorRegistry
from multiagent.routing.executor_capabilities import CapabilityEvidence, ExecutorDescriptor, VerifiedOperatorContext, descriptor_from_declaration
from multiagent.services import ApplicationServices, ServiceError
from multiagent.services.assignment import AssignmentServices
from multiagent.tasks.envelopes import TASK_RESULT_SCHEMA

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
RESULT = {"schema": TASK_RESULT_SCHEMA, "base_commit": "", "patch": None, "summary": "Did the work.",
          "decisions": [], "contract_changes": "", "tests_not_run": [], "requests": []}
MARK = "UNIQUE-MARK-7731"
OBSERVED = effort_levels.OBSERVED_EVENT
HELP_EVENT = "executor.effort_levels_read"
SIX_KEYS = {"executor_id", "model", "level", "version", "outcome", "at"}


# --------------------------------------------------------------------------- the pure function

def _obs(model, level, outcome, version="1.0"):
    return {"model": model, "level": level, "version": version, "outcome": outcome}


def test_the_catalog_with_vendor_docs_is_unverified_and_with_an_operator_test_is_checked():
    docs = effort_levels.effective_levels(["low", "high"], "vendor_docs", ["xhigh"], [], model="m", version="1")
    assert docs.levels == ("low", "high", "xhigh") and docs.refused == ()
    assert set(docs.states.values()) == {effort_levels.UNVERIFIED}
    tested = effort_levels.effective_levels(["low", "high"], "operator_test", ["xhigh"], [], model="m", version="1")
    assert tested.states == {"low": "checked", "high": "checked", "xhigh": "unverified"}


def test_an_acceptance_checks_the_level_for_that_model_in_any_version():
    seen = [_obs("m1", "high", "accepted", version="1.0")]
    here = effort_levels.effective_levels(["low", "high"], "vendor_docs", [], seen, model="m1", version="2.0")
    other = effort_levels.effective_levels(["low", "high"], "vendor_docs", [], seen, model="m2", version="2.0")
    assert here.states == {"low": "unverified", "high": "checked"}
    assert other.states == {"low": "unverified", "high": "unverified"}


def test_a_refusal_hides_the_level_only_for_that_model_and_that_version():
    seen = [_obs("m1", "high", "refused", version="1.0")]
    same = effort_levels.effective_levels(["low", "high"], "vendor_docs", [], seen, model="m1", version="1.0")
    assert same.levels == ("low",) and same.refused == ("high",) and "high" not in same.states
    newer = effort_levels.effective_levels(["low", "high"], "vendor_docs", [], seen, model="m1", version="1.1")
    assert newer.levels == ("low", "high") and newer.refused == () and newer.states["high"] == "unverified"
    other = effort_levels.effective_levels(["low", "high"], "vendor_docs", [], seen, model="m2", version="1.0")
    assert other.levels == ("low", "high")


def test_the_latest_word_about_a_level_wins():
    refused_then_accepted = [_obs("", "high", "refused"), _obs("", "high", "accepted")]
    accepted_then_refused = [_obs("", "high", "accepted"), _obs("", "high", "refused")]
    one = effort_levels.effective_levels(["high"], "vendor_docs", [], refused_then_accepted, model=None, version="1.0")
    two = effort_levels.effective_levels(["high"], "vendor_docs", [], accepted_then_refused, model=None, version="1.0")
    assert one.states == {"high": "checked"} and one.refused == ()
    assert two.levels == () and two.refused == ("high",)


def test_the_refusal_rule_needs_the_level_as_a_word_and_the_word_effort_or_reasoning():
    assert effort_levels.refusal_in_text("Error: reasoning effort 'xhigh' is not supported", "xhigh")
    assert effort_levels.refusal_in_text("unsupported EFFORT level: xhigh", "xhigh")
    assert not effort_levels.refusal_in_text("unsupported effort level: xhighest", "xhigh")
    assert not effort_levels.refusal_in_text("xhigh is not supported", "xhigh")
    assert not effort_levels.refusal_in_text("the effort failed", "xhigh")
    assert not effort_levels.refusal_in_text(None, "xhigh")


# --------------------------------------------------------------------------- a world with a fake app

def _side(amount):
    return {"amount": amount, "denominator": 1_000_000, "unit": "token", "currency": "USD", "source": "unit test",
            "provenance": "catalog_declared", "valid_from": "2025-01-01T00:00:00Z", "valid_until": "2035-01-01T00:00:00Z"}


def _spec(model_id, name, level, amount):
    return ModelSpec(
        model_id, "ollama", name, "local", True, False, capabilities=frozenset({"text_generation"}),
        roles=frozenset({"assistant"}), permissions=frozenset(), permissions_required=frozenset(),
        allowed_data_classes=None, pricing={"input": _side(amount), "output": _side(amount * 2)}, level=level,
        classification="classified")


MODELS = {spec.id: spec for spec in (_spec("fake_small", "fake-small", "T1", 0.1), _spec("fake_big", "fake-big", "T3", 0.9))}
PROFILE = {
    "version": 1, "enabled": True, "mode": "supervised",
    "levels": {"work": {"max": "T2"}, "review": {"min": "T3"}},
    "effort": {"work": "low", "review": "medium"}, "economic_selection": True,
    "required_capabilities": ["structured_output"], "required_roles": [], "required_permissions": [],
    "allowed_permissions": [], "execution_modes": ["auto", "local", "cloud"], "require_health": False,
    "max_retries_per_candidate": 0,
}


def _evidence(provenance, *values):
    return {"status": "supported", "source": "unit test", "provenance": provenance, "scope": "test",
            "observed_at": "2026-12-10", "values": list(values)}


class FakeApp:
    """An automatic executor adapter whose launch answers what the test scripted; ``EFFORT_HELP_FLAGS`` marks that it
    passes the effort."""

    version = "1"
    EFFORT_HELP_FLAGS = ("--effort",)

    def __init__(self, adapter_id):
        self.adapter_id = adapter_id
        self.requests = []
        self.script = {}

    def describe(self, config):
        declared = descriptor_from_declaration(self.adapter_id, {"surface": self.adapter_id, **dict(config)})
        data = {**declared.to_dict(), "mode": "automatic", "adapter_id": self.adapter_id, "provenance": "adapter_declaration"}
        return ExecutorDescriptor(**data)

    def build_command(self, request):
        return [sys.executable, "--version"]

    def build_resume_command(self, request, session_id):
        return [sys.executable, "--version"]

    def render_prompt(self, request):
        return ""

    def parse_output(self, stdout):
        return None, None, None

    def classify_failure(self, exit_code, stderr):
        return None

    def open_target(self, session_id):
        return None

    def resume(self, request, session_id):
        return self.launch(request)

    def launch(self, request):
        self.requests.append(request)
        status = self.script.get("status", RunStatus.COMPLETED)
        ok = status is RunStatus.COMPLETED
        command = CommandRecord(argv=(sys.executable,), cwd=str(request.workdir), started_at=NOW.isoformat(),
                                exit_code=0 if ok else 1)
        session = self.script.get("session", str(uuid.uuid4()))
        return ExecutorRunResult(status=status, session_id=session, result_envelope=RESULT if ok else None, usage=None,
                                 command=command, stderr_tail=self.script.get("stderr", ""),
                                 failure_kind=self.script.get("failure_kind"))


class FakeAppWithoutFlags(FakeApp):
    """An app that ignores the effort (Claude, agy): no ``EFFORT_HELP_FLAGS``."""
    EFFORT_HELP_FLAGS = None


def verified():
    return VerifiedOperatorContext("ops", "agent:verified", grants=frozenset(), provenance="test", verified=True)


def make_world(tmp_path, *, provenance="vendor_docs", levels=("low", "medium"), adapter_class=FakeApp, profile=None,
               tasks=8):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False)
    services = ApplicationServices.create(settings)
    catalog = services.system.catalog
    catalog.models = dict(MODELS)
    catalog.routing_profiles = {"economic": dict(profile or PROFILE)}
    adapter = adapter_class("fake_cli")
    declaration = {"surface": "fake_cli", "adapter_id": "fake_cli", "enabled": True,
                   "model_support": _evidence("operator_test", "fake-small", "fake-big"),
                   "effort_support": _evidence(provenance, *levels), "noninteractive_launch": _evidence("operator_test", "fake")}
    config = {"version": 1, "executors": {"fake_cli": declaration}, "requirement_map": {}, "data_classifications": {},
              "profiles": {"auto": {"version": 1, "enabled": True, "executor_ids": ["fake_cli"], "permission_ceiling": [],
                                    "model_routing_profile_id": "economic"}},
              "operator_boundary": {"operator_id": "ops", "authorized_aliases": ["agent:verified"],
                                    "claim_actor_alias": "agent:verified", "operator_grants": [],
                                    "alias_grants": {"agent:verified": []}}}
    catalog.executor_routing = config
    catalog.executor_routing_valid = True
    services.assignment = AssignmentServices(services, registry=ExecutorRegistry(config, [adapter]))
    services.executors.clock = lambda: NOW
    services.tasks.create_group("ORQ", "Orchestration", actor="user", authorized=True)
    for number in range(1, tasks + 1):
        services.tasks.create_task("ORQ", f"T{number}", f"Task {number}", actor="user",
                                   objective=f"Do it. {MARK}")
    services.connections._last["fake_cli"] = {"id": "fake_cli", "version": "1.0"}
    return SimpleNamespace(services=services, adapter=adapter)


def set_version(world, version):
    world.services.connections._last["fake_cli"] = {"id": "fake_cli", "version": version}


def record_help(world, levels, version="1.0"):
    store = world.services.tasks.store
    with store.transaction() as conn:
        store.append_event(conn, HELP_EVENT, actor="system:connections", ref="fake_cli", cause="test", payload={
            "executor_id": "fake_cli", "version": version, "levels": list(levels), "outcome": "listed_in_help",
            "at": NOW.isoformat()})


def run(world, task="T1", **kwargs):
    kwargs.setdefault("executor_id", "fake_cli")
    kwargs.setdefault("operator_context", verified())
    return world.services.executors.run_task(task, **kwargs)


def observed(world):
    with world.services.tasks.store.db.connect() as conn:
        rows = conn.execute("SELECT ref, task_id, group_id, payload_json FROM team_events WHERE type=? ORDER BY seq",
                            (OBSERVED,)).fetchall()
    return [{"ref": ref, "task_id": task_id, "group_id": group_id, "payload": json.loads(payload)}
            for ref, task_id, group_id, payload in rows]


def option(world):
    (row,) = world.services.executors._composer_options()["executors"]
    return row


# --------------------------------------------------------------------------- criteria 1 and 2: the levels a person names

def test_a_level_from_the_help_is_not_refused_and_an_unknown_one_still_is(tmp_path):
    world = make_world(tmp_path)
    with pytest.raises(ServiceError) as caught:
        run(world, effort="xhigh", model="fake-small")
    assert caught.value.status == 409 and caught.value.details["reason"] == "effort_not_supported"
    record_help(world, ["low", "xhigh"])

    out = run(world, effort="xhigh", model="fake-small")

    assert out["outcome"] == "submitted" and out["effort"] == "xhigh"
    assert world.adapter.requests[-1].effort == "xhigh"
    with pytest.raises(ServiceError) as caught:
        run(world, "T2", effort="turbo", model="fake-small")
    assert caught.value.status == 409 and caught.value.details["reason"] == "effort_not_supported"
    assert world.services.tasks.get_task("T2")["state"] == "open"


def test_the_composer_offers_the_help_levels_as_unverified(tmp_path):
    world = make_world(tmp_path)
    record_help(world, ["low", "xhigh"])

    row = option(world)

    assert row["efforts"] == ["low", "medium", "xhigh"]
    assert row["effort_states"] == {"low": "unverified", "medium": "unverified", "xhigh": "unverified"}
    assert row["effort_refused"] == {}
    assert {"executor_id", "surface", "mode", "available", "models", "efforts"} <= set(row)


def test_the_catalog_from_an_operator_test_is_checked_in_the_composer(tmp_path):
    world = make_world(tmp_path, provenance="operator_test")
    assert option(world)["effort_states"] == {"low": "checked", "medium": "checked"}


# --------------------------------------------------------------------------- criterion 3: an accepted attempt

def test_an_attempt_with_a_session_records_the_level_as_accepted(tmp_path):
    world = make_world(tmp_path)

    run(world, effort="low", model="fake-small")

    (item,) = observed(world)
    assert item["ref"] == "fake_cli" and item["task_id"] == "" and item["group_id"] == ""
    payload = item["payload"]
    assert payload["outcome"] == "accepted" and payload["level"] == "low" and payload["model"] == "fake-small"
    assert payload["executor_id"] == "fake_cli" and payload["version"] == "1.0"
    row = option(world)
    assert row["effort_states"]["low"] == "checked" and row["effort_states"]["medium"] == "unverified"


def test_the_same_acceptance_is_not_written_twice(tmp_path):
    world = make_world(tmp_path)
    run(world, effort="low", model="fake-small")
    run(world, "T2", effort="low", model="fake-small")
    run(world, "T3", effort="low", model="fake-big")
    assert [(item["payload"]["model"], item["payload"]["level"]) for item in observed(world)] == [
        ("fake-small", "low"), ("fake-big", "low")]


def test_the_default_model_is_recorded_with_an_empty_model(tmp_path):
    world = make_world(tmp_path)
    run(world, effort="low")
    (item,) = observed(world)
    assert item["payload"]["model"] == ""


# --------------------------------------------------------------------------- criterion 4: a refused attempt

def _refuse(world, task="T1", level="xhigh", model="fake-small", text=None):
    world.adapter.script = {"status": RunStatus.FAILED, "session": None, "failure_kind": FailureKind.OTHER,
                            "stderr": text or f"error: reasoning effort '{level}' is not supported by this model"}
    return run(world, task, effort=level, model=model)


def test_a_failure_without_a_session_that_names_the_level_records_a_refusal(tmp_path):
    world = make_world(tmp_path)
    record_help(world, ["low", "xhigh"])

    out = _refuse(world)

    assert out["outcome"] == "failed"
    (item,) = observed(world)
    assert item["payload"]["outcome"] == "refused" and item["payload"]["level"] == "xhigh"
    row = option(world)
    assert "xhigh" in row["efforts"]                                    # another model still takes it
    assert row["effort_refused"] == {"fake-small": ["xhigh"]}
    world.adapter.script = {}
    with pytest.raises(ServiceError) as caught:
        run(world, "T2", effort="xhigh", model="fake-small")
    assert caught.value.status == 409 and caught.value.details["reason"] == "effort_not_supported"
    assert caught.value.details["refused_for_model"] == "fake-small"
    assert run(world, "T3", effort="xhigh", model="fake-big")["outcome"] == "submitted"


def test_a_level_refused_by_every_model_leaves_the_composer_list(tmp_path):
    world = make_world(tmp_path)
    record_help(world, ["xhigh"])
    _refuse(world, "T1", model="fake-small")
    _refuse(world, "T2", model="fake-big")
    row = option(world)
    assert "xhigh" not in row["efforts"] and "xhigh" not in row["effort_states"]
    assert row["effort_refused"] == {"fake-big": ["xhigh"], "fake-small": ["xhigh"]}


# --------------------------------------------------------------------------- criterion 5: a new version

def test_a_new_version_forgets_the_refusal_but_keeps_the_acceptance(tmp_path):
    world = make_world(tmp_path)
    record_help(world, ["xhigh"])
    run(world, "T1", effort="low", model="fake-small")
    _refuse(world, "T2")
    assert option(world)["effort_refused"] == {"fake-small": ["xhigh"]}

    set_version(world, "1.1")

    row = option(world)
    assert row["effort_refused"] == {} and row["effort_states"]["xhigh"] == "unverified"
    assert row["effort_states"]["low"] == "checked"
    world.adapter.script = {}
    assert run(world, "T3", effort="xhigh", model="fake-small")["outcome"] == "submitted"


def test_a_restart_learns_again_from_the_stored_events(tmp_path):
    world = make_world(tmp_path)
    record_help(world, ["xhigh"])
    run(world, "T1", effort="low", model="fake-small")
    _refuse(world, "T2")
    before = option(world)

    # A new process starts with an empty ledger: everything it knows comes from the stored events.
    world.services.executors._effort_ledger = type(world.services.executors._effort_ledger)()

    after = option(world)
    assert after["effort_states"] == before["effort_states"] and after["effort_refused"] == {"fake-small": ["xhigh"]}
    assert after["effort_states"]["low"] == "checked"


# --------------------------------------------------------------------------- criterion 6: nothing recorded

@pytest.mark.parametrize("script", [
    {"status": RunStatus.QUOTA_EXHAUSTED, "session": None, "failure_kind": FailureKind.PLAN_LIMIT,
     "stderr": "usage limit: reasoning effort high"},
    {"status": RunStatus.TIMEOUT, "session": None, "stderr": "effort high timed out"},
    {"status": RunStatus.CANCELLED, "session": None, "stderr": "effort high cancelled"},
    {"status": RunStatus.FAILED, "session": None, "failure_kind": FailureKind.PERMISSION_DENIED,
     "stderr": "effort high permission denied"},
    {"status": RunStatus.FAILED, "session": None, "failure_kind": FailureKind.AUTHENTICATION,
     "stderr": "effort high: not signed in"},
    {"status": RunStatus.FAILED, "session": None, "failure_kind": FailureKind.BLOCKED_OPEN_SESSION,
     "stderr": "effort high: the session is open"},
    {"status": RunStatus.FAILED, "session": None, "failure_kind": None, "stderr": "something else broke"},
    {"status": RunStatus.QUOTA_EXHAUSTED, "session": str(uuid.uuid4()), "failure_kind": FailureKind.RATE_LIMITED,
     "stderr": "slow down"},
])
def test_failures_that_are_not_a_refusal_record_nothing(tmp_path, script):
    world = make_world(tmp_path)
    world.adapter.script = script

    run(world, effort="medium", model="fake-small")

    assert observed(world) == []


def test_an_attempt_without_a_level_records_nothing(tmp_path):
    world = make_world(tmp_path)
    run(world, model="fake-small")
    assert world.adapter.requests[-1].effort is None and observed(world) == []


def test_an_app_that_does_not_pass_the_effort_records_nothing(tmp_path):
    world = make_world(tmp_path, adapter_class=FakeAppWithoutFlags)
    run(world, effort="low", model="fake-small")
    assert world.adapter.requests[-1].effort == "low" and observed(world) == []


# --------------------------------------------------------------------------- criterion 7: no text of the task or output

def test_no_observation_holds_text_of_the_task_or_the_output(tmp_path):
    world = make_world(tmp_path)
    record_help(world, ["xhigh"])
    run(world, "T1", effort="low", model="fake-small")
    _refuse(world, "T2", text=f"error: reasoning effort 'xhigh' is not supported {MARK}")

    items = observed(world)

    assert [item["payload"]["outcome"] for item in items] == ["accepted", "refused"]
    for item in items:
        assert set(item["payload"]) == SIX_KEYS
        assert MARK not in json.dumps(item)
        assert isinstance(item["payload"]["at"], str)


def test_the_level_and_model_of_an_observation_are_cut(tmp_path):
    world = make_world(tmp_path)
    service = world.services.executors
    long_model = "m" * 400
    service._observe_effort("fake_cli", long_model, "low", "accepted", "1.0")
    (item,) = observed(world)
    assert len(item["payload"]["model"]) == effort_levels.MAX_OBSERVED_TEXT


# --------------------------------------------------------------------------- criterion 8: the profile

def test_the_profile_never_sends_a_level_that_only_the_help_has(tmp_path):
    world = make_world(tmp_path, profile={**PROFILE, "effort": {"work": "high", "review": "medium"}})
    record_help(world, ["high"])

    out = run(world, profile_id="auto", step_kind="work")

    assert out["effort"] is None and world.adapter.requests[-1].effort is None
    assert any(note.startswith("effort_not_sent") for note in out["selection"]["notes"])


def test_the_economic_profile_sends_its_catalog_level_and_drops_one_the_app_refused(tmp_path):
    world = make_world(tmp_path)
    first = run(world, "T1", profile_id="auto", step_kind="review")
    assert (first["model"], first["effort"]) == ("fake-big", "medium")
    assert first["selection"]["notes"] == []
    _refuse(world, "T2", level="medium", model="fake-big")
    world.adapter.script = {}

    out = run(world, "T3", profile_id="auto", step_kind="review")

    assert out["model"] == "fake-big" and out["effort"] is None
    assert "effort_not_sent: refused_for_model" in out["selection"]["notes"]
    assert world.adapter.requests[-1].effort is None


# --------------------------------------------------------------------------- the same view at the other sites

def test_a_resume_checks_the_same_view_as_a_launch(tmp_path):
    world = make_world(tmp_path)
    record_help(world, ["xhigh"])
    service = world.services.executors
    descriptor = world.services.assignment.registry.snapshot()["fake_cli"]

    open_ = service._effort_evidence("fake_cli", descriptor, "fake-small")
    assert open_.values == frozenset({"low", "medium", "xhigh"})
    _refuse(world)
    after = service._effort_evidence("fake_cli", descriptor, "fake-small")
    assert after.values == frozenset({"low", "medium"})
    assert service._effort_evidence("fake_cli", descriptor, "fake-big").values == frozenset({"low", "medium", "xhigh"})


def test_evidence_that_is_not_a_closed_list_passes_through_untouched(tmp_path):
    world = make_world(tmp_path)
    service = world.services.executors
    descriptor = world.services.assignment.registry.snapshot()["fake_cli"]
    unknown = replace(descriptor, effort_support=CapabilityEvidence())
    assert service._effort_evidence("fake_cli", unknown, "fake-small") is unknown.effort_support
