from __future__ import annotations

from pathlib import Path

import pytest

from multiagent.config import Settings
from multiagent.services import ApplicationServices, ServiceError
from multiagent.services import tasks as task_module


@pytest.fixture
def tasks(tmp_path: Path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False,
                        gemini_api_key="", openai_api_key="", openai_enabled=False)
    return ApplicationServices.create(settings, dry_run=True).tasks


def test_reopen_preserves_attempt_and_requires_cause_revision(tasks):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    tasks.create_task("G", "T", "Task", actor="user", file_scope=["src/a"])
    tasks.transition("T", "claim", actor="agent:a")
    tasks.transition("T", "start", actor="agent:a")
    tasks.transition("T", "submit", actor="agent:a")
    submitted = tasks.get_task("T")
    with pytest.raises(ServiceError):
        tasks.transition("T", "reopen", actor="user", expected_revision=submitted["revision"])
    reopened = tasks.transition("T", "reopen", actor="user", cause="superseded",
                                expected_revision=submitted["revision"])
    assert reopened["state"] == "open" and reopened["attempt"] == 1
    assert reopened["assignee"] == "" and reopened["lock_policy"] == {"shared_scope": [], "workspace_scope": []}
    assert tasks.events(task_id="T")[-1]["type"] == "task.reopened"
    with pytest.raises(ServiceError):
        tasks.transition("T", "reopen", actor="user", cause="stale", expected_revision=submitted["revision"])


def test_scope_stale_noop_and_partition_validation(tasks):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    tasks.create_task("G", "T", "Task", actor="user", file_scope=["src/a"])
    task = tasks.get_task("T")
    same = tasks.update_scope("T", file_scope=["src/a"], actor="user", expected_revision=task["revision"])
    assert same["revision"] == task["revision"]
    with pytest.raises(ServiceError):
        tasks.update_scope("T", file_scope=["src/b"], actor="user", expected_revision=task["revision"] - 1)
    tasks.transition("T", "claim", actor="agent:a")
    claimed = tasks.get_task("T")
    changed = tasks.update_scope("T", file_scope=["src/b"], actor="agent:a",
                                 expected_revision=claimed["revision"])
    assert changed["file_scope"] == ["src/b"]
    tasks.transition("T", "start", actor="agent:a")
    with pytest.raises(ServiceError):
        tasks.update_scope("T", file_scope=["src/c"], actor="agent:a",
                           expected_revision=tasks.get_task("T")["revision"])


def test_group_close_requires_delivery_and_group_revision(tasks):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    group = tasks.get_group("G")
    assert group["lifecycle_state"] == "open" and group["revision"] == 1
    tasks.create_task("G", "T", "Task", actor="user")
    tasks.transition("T", "claim", actor="agent:a")
    tasks.transition("T", "start", actor="agent:a")
    tasks.transition("T", "submit", actor="agent:a")
    current = tasks.get_group("G")
    with pytest.raises(ServiceError):
        tasks.set_group_state("G", "closed", actor="user", cause="complete",
                              expected_revision=current["revision"])
    tasks.record_delivery_fact("T", delivery_ref="report://delivery", delivery_sha256="a" * 64,
                               has_patch=False, patchset_sha256="", actor="user")
    closed = tasks.set_group_state("G", "closed", actor="user", cause="complete",
                                   expected_revision=tasks.get_group("G")["revision"])
    assert closed["lifecycle_state"] == "closed" and closed["revision"] == 2
    with pytest.raises(ServiceError):
        tasks.create_task("G", "T2", "Task 2", actor="user")
    reopened = tasks.create_task("G", "T2", "Task 2", actor="user", reopen_group=True,
                                expected_group_revision=closed["revision"], cause="follow-up")
    assert reopened["id"] == "T2" and tasks.get_group("G")["lifecycle_state"] == "open"
    assert tasks.get_group("G")["revision"] == 3


@pytest.mark.parametrize("terminal", ["accepted", "failed", "cancelled"])
def test_reopen_supported_terminal_states_and_keeps_attempt_and_results(tasks, terminal):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    tasks.create_task("G", "T", "Task", actor="user")
    if terminal == "accepted":
        tasks.transition("T", "claim", actor="agent:a")
        tasks.transition("T", "start", actor="agent:a")
        tasks.transition("T", "submit", actor="agent:a")
        tasks.transition("T", "accept", actor="user")
    elif terminal == "failed":
        tasks.transition("T", "claim", actor="agent:a")
        tasks.transition("T", "fail", actor="agent:a")
    else:
        tasks.transition("T", "cancel", actor="user")
    before = tasks.get_task("T")
    reopened = tasks.transition("T", "reopen", actor="user", cause="retry",
                                expected_revision=before["revision"])
    assert reopened["state"] == "open" and reopened["attempt"] == before["attempt"]


def test_reopen_rejects_validating_until_gate_abort(tasks):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    tasks.create_task("G", "T", "Task", actor="user")
    tasks.transition("T", "claim", actor="agent:a")
    tasks.transition("T", "start", actor="agent:a")
    tasks.transition("T", "submit", actor="agent:a")
    tasks._services.gates.set_task_gate("T", ["review"], actor="user")
    with tasks.store.transaction() as conn:
        tasks._apply(conn, "T", "gate_start", actor="user", cause="test", gate=True, event="gate.started")
    before = tasks.get_task("T")
    with pytest.raises(ServiceError):
        tasks.transition("T", "reopen", actor="user", cause="redo",
                         expected_revision=before["revision"])
    assert tasks.get_task("T")["revision"] == before["revision"]
    tasks._services.gates.abort_gate("T", actor="user", cause="aborted")
    submitted = tasks.get_task("T")
    assert tasks.transition("T", "reopen", actor="user", cause="redo",
                             expected_revision=submitted["revision"])["state"] == "open"


@pytest.mark.parametrize("kind", ["native", "legacy"])
def test_start_resume_revalidate_invalidated_dependency_without_writes(tasks, kind):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    tasks.create_task("G", "P", "Prerequisite", actor="user")
    tasks.transition("P", "claim", actor="agent:p")
    tasks.transition("P", "start", actor="agent:p")
    tasks.transition("P", "submit", actor="agent:p")
    if kind == "native":
        tasks.transition("P", "accept", actor="user")
    else:
        tasks.set_release_mode("G", "terminada", actor="user")
        tasks.record_delivery_fact("P", delivery_ref="report://delivery", delivery_sha256="a" * 64,
                                   has_patch=False, patchset_sha256="", actor="user")
    tasks.create_task("G", "D", "Dependent", actor="user", depends_on=(
        ["P"] if kind == "native" else []), release_dependencies=(
        [{"depends_on_id": "P", "source_ref": "report://source"}] if kind == "legacy" else []),
        file_scope=["src/d"])
    tasks.transition("D", "claim", actor="agent:d")
    tasks.transition("D", "start", actor="agent:d")
    tasks.transition("D", "pause", actor="agent:d")
    if kind == "native":
        tasks.transition("P", "reopen", actor="user", cause="invalidate",
                         expected_revision=tasks.get_task("P")["revision"])
    else:
        tasks.reset_release_facts("P", actor="user", reason="invalidate")
    before = tasks.get_task("D")
    events = tasks.events(task_id="D")
    with pytest.raises(ServiceError):
        tasks.transition("D", "resume", actor="agent:d", expected_revision=before["revision"])
    after = tasks.get_task("D")
    assert (after["state"], after["attempt"], after["revision"]) == (
        before["state"], before["attempt"], before["revision"])
    assert tasks.events(task_id="D") == events


def test_paused_workspace_scope_conflicts_with_other_paused_shared_scope(tasks):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    for task_id in ("W", "S"):
        tasks.create_task("G", task_id, task_id, actor="user", file_scope=["src/x"])
    tasks.transition("W", "claim", actor="agent:w", actor_domain="workspace:w")
    tasks.transition("W", "start", actor="agent:w")
    tasks.transition("W", "pause", actor="agent:w")
    paused = tasks.get_task("W")
    tasks.update_scope("W", file_scope=["src/x"], actor="agent:w", expected_revision=paused["revision"],
                       lock_policy={"shared_scope": [], "workspace_scope": ["src/x"]},
                       workspace_domain="workspace:w")
    tasks.transition("S", "claim", actor="agent:s", actor_domain="workspace:s")
    tasks.transition("S", "start", actor="agent:s")
    tasks.transition("S", "pause", actor="agent:s")
    w = tasks.get_task("W")
    with pytest.raises(ServiceError):
        tasks.update_scope("W", file_scope=["src/x"], actor="agent:w", expected_revision=w["revision"],
                           lock_policy={"shared_scope": [], "workspace_scope": ["src/x"]},
                           workspace_domain="workspace:w")


def test_closed_group_invalid_task_creation_rolls_back_reopen(tasks):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    tasks.create_task("G", "T", "Task", actor="user")
    tasks.transition("T", "claim", actor="agent:a")
    tasks.transition("T", "start", actor="agent:a")
    tasks.transition("T", "submit", actor="agent:a")
    tasks.record_delivery_fact("T", delivery_ref="report://delivery", delivery_sha256="a" * 64,
                               has_patch=False, patchset_sha256="", actor="user")
    closed = tasks.set_group_state("G", "closed", actor="user", cause="finish",
                                   expected_revision=tasks.get_group("G")["revision"])
    events = tasks.events(group_id="G")
    with pytest.raises(ServiceError):
        tasks.create_task("G", "bad", "Invalid", actor="user", reopen_group=True,
                          expected_group_revision=closed["revision"], cause="follow-up",
                          depends_on=["missing"])
    assert tasks.get_group("G")["lifecycle_state"] == "closed"
    assert tasks.get_group("G")["revision"] == closed["revision"]
    assert tasks.events(group_id="G") == events


@pytest.mark.parametrize("domain", [None, "workspace:one"])
def test_paused_workspace_unknown_or_same_domain_conflicts_with_claim(tasks, domain):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    tasks.create_task("G", "W", "Workspace", actor="user", file_scope=["src/x"])
    tasks.create_task("G", "C", "Claim", actor="user", file_scope=["src/x"])
    tasks.transition("W", "claim", actor="agent:w", actor_domain="workspace:one")
    tasks.transition("W", "start", actor="agent:w")
    tasks.transition("W", "pause", actor="agent:w")
    paused = tasks.get_task("W")
    tasks.update_scope("W", file_scope=["src/x"], actor="agent:w", expected_revision=paused["revision"],
                       lock_policy={"shared_scope": [], "workspace_scope": ["src/x"]},
                       workspace_domain=domain or "")
    with pytest.raises(ServiceError):
        tasks.transition("C", "claim", actor="agent:c", actor_domain="workspace:one")


def test_group_mutators_advance_revision_only_on_change(tasks):
    group = tasks.create_group("G", "Group", actor="user")
    same = tasks.update_group("G", actor="user", title="Group")
    assert same["revision"] == group["revision"]
    tasks._services.gates.set_group_gate("G", ["review"], actor="user")
    assert tasks.get_group("G")["revision"] == 2
    tasks._services.gates.set_group_gate("G", ["review"], actor="user")
    assert tasks.get_group("G")["revision"] == 2


def test_scope_claimed_rejects_non_assignee_without_writes(tasks):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    tasks.create_task("G", "T", "Task", actor="user", file_scope=["src/a"])
    tasks.transition("T", "claim", actor="agent:a")
    before = tasks.get_task("T")
    events = tasks.events(task_id="T")
    with pytest.raises(ServiceError):
        tasks.update_scope("T", file_scope=["src/b"], actor="agent:other",
                           expected_revision=before["revision"])
    after = tasks.get_task("T")
    assert (after["state"], after["revision"], after["file_scope"], after["lock_policy"]) == (
        before["state"], before["revision"], before["file_scope"], before["lock_policy"])
    assert tasks.events(task_id="T") == events


def test_needs_changes_scope_stays_global_and_owner_only(tasks):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    tasks.create_task("G", "T", "Task", actor="user", file_scope=["src/a"])
    tasks.transition("T", "claim", actor="agent:a")
    tasks.transition("T", "start", actor="agent:a")
    tasks.transition("T", "submit", actor="agent:a")
    task = tasks.transition("T", "request_changes", actor="user")
    assert task["state"] == "needs_changes"
    with pytest.raises(ServiceError):
        tasks.update_scope("T", file_scope=["src/b"], actor="user", expected_revision=task["revision"])
    updated = tasks.update_scope("T", file_scope=["src/b"], actor="agent:a",
                                 expected_revision=task["revision"])
    assert updated["lock_policy"] == {"shared_scope": ["src/b"], "workspace_scope": []}


def test_native_needs_changes_start_rechecks_global_lock(tasks):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    for task_id in ("T", "O"):
        tasks.create_task("G", task_id, task_id, actor="user", file_scope=["src/a"])
    tasks.transition("T", "claim", actor="agent:a")
    tasks.transition("T", "start", actor="agent:a")
    tasks.transition("T", "submit", actor="agent:a")
    tasks.transition("T", "request_changes", actor="user")
    # Simulate another active lock on a previously unscoped imported row.
    with tasks.store.transaction() as conn:
        conn.execute("UPDATE tasks SET state='running',assignee='agent:o',lock_policy_json='{}' WHERE id='O'")
    before = tasks.get_task("T")
    events = tasks.events(task_id="T")
    with pytest.raises(ServiceError):
        tasks.transition("T", "start", actor="agent:a", expected_revision=before["revision"])
    after = tasks.get_task("T")
    assert (after["state"], after["attempt"], after["revision"]) == (
        before["state"], before["attempt"], before["revision"])
    assert tasks.events(task_id="T") == events


def test_create_context_refs_are_validated_persisted_once_and_returned(tasks):
    tasks.create_group("G", "Group", actor="user")
    created = tasks.create_task("G", "T", "Task", actor="user",
                                context_refs=["doc://docs/spec.md", "report://release", "doc://docs/spec.md"])
    assert created["revision"] == 1
    events = tasks.events(task_id="T")
    assert [event["type"] for event in events] == ["task.created"]
    envelope = tasks._services.envelopes.get_envelope("T")
    assert envelope["context_refs"] == ["doc://docs/spec.md", "report://release"]


def test_invalid_create_context_ref_does_not_reopen_group_or_write(tasks):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    tasks.create_task("G", "T", "Task", actor="user")
    tasks.transition("T", "claim", actor="agent:a")
    tasks.transition("T", "start", actor="agent:a")
    tasks.transition("T", "submit", actor="agent:a")
    tasks.record_delivery_fact("T", delivery_ref="report://delivery", delivery_sha256="a" * 64,
                               has_patch=False, patchset_sha256="", actor="user")
    closed = tasks.set_group_state("G", "closed", actor="user", cause="done",
                                   expected_revision=tasks.get_group("G")["revision"])
    events = tasks.events(group_id="G")
    for refs in (["bad://reference"], [f"doc://docs/{index}.md" for index in range(21)]):
        with pytest.raises(ServiceError):
            tasks.create_task("G", "NEW", "New task", actor="user", reopen_group=True,
                              expected_group_revision=closed["revision"], cause="follow-up",
                              context_refs=refs)
        assert tasks.get_group("G")["lifecycle_state"] == "closed"
        assert tasks.get_group("G")["revision"] == closed["revision"]
        assert [task["id"] for task in tasks.list_tasks(group_id="G")] == ["T"]
        assert tasks.events(group_id="G") == events


# -------- the GUI's task views and the person's review (ORQ-T68) --------
FOLDER = "fld-0123456789ab"
PERSON = "user:operator"
PLAN = {
    "schema": "maf.project-template/1", "id": "synthetic-plan", "title": "Synthetic plan",
    "stages": [{"code": "INV", "title": "Research", "tasks": [{"id": "T01", "title": "Audience study"}]}],
}


@pytest.fixture
def services(tmp_path: Path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False,
                        gemini_api_key="", openai_api_key="", openai_enabled=False)
    found = ApplicationServices.create(settings, dry_run=True)
    yield found
    found.runs.close()


def delivered(services, task_id: str = "T", group: str = "G") -> dict:
    """A task of a group without a project, delivered with a result (attempt 1) and waiting for its review."""
    tasks = services.tasks
    if tasks.store.get_group(group) is None:
        tasks.create_group(group, "Group", actor="user", authorized=True)
    tasks.create_task(group, task_id, "Task", actor="user")
    tasks.transition(task_id, "claim", actor="agent:a")
    tasks.transition(task_id, "start", actor="agent:a")
    services.envelopes.submit_result(task_id, {"summary": "Done."}, actor="agent:a")
    return tasks.get_task(task_id)


def refusal(call) -> ServiceError:
    with pytest.raises(ServiceError) as caught:
        call()
    return caught.value


def test_task_groups_and_tasks_filter_by_folder_project_and_group_most_recent_first(services):
    tasks = services.tasks
    tasks.create_group("CLI", "Launched from the executor view", actor="user", authorized=True)
    tasks.create_task("CLI", "CLI-1", "Change the page", actor="user")
    tasks.create_task("CLI", "CLI-2", "Review the page", actor="user", depends_on=["CLI-1"])
    tasks._edit_continuity("CLI-1", {"folder_id": FOLDER}, actor="user")      # as a launch in that folder leaves it
    plan = services.projects.plan(PLAN, key="mkt")
    project = services.projects.create(PLAN, key="mkt", plan_sha256=plan["plan_sha256"], actor="user:ana")
    tasks.create_group("OTHER", "Other work", actor="user", authorized=True)
    tasks.create_task("OTHER", "OTHER-1", "Other", actor="user")
    tasks.transition("CLI-1", "claim", actor="agent:a")                            # the latest activity

    groups = task_module.list_task_groups(tasks)

    staged = {group["id"] for group in tasks.list_groups() if group.get("project_id") == project["id"]}
    assert staged and [group["id"] for group in groups][:2] == ["CLI", "OTHER"]
    assert {group["id"] for group in groups} == {"CLI", "OTHER", *staged}
    assert [group["last_activity_seq"] for group in groups] == sorted(
        (group["last_activity_seq"] for group in groups), reverse=True)
    by_folder = task_module.list_task_groups(tasks, folder_id=FOLDER)
    assert [group["id"] for group in by_folder] == ["CLI"] and by_folder[0]["project_id"] is None
    assert by_folder[0]["counts"] == {"claimed": 1, "blocked": 1} and by_folder[0]["label"]["text"]
    assert {group["id"] for group in task_module.list_task_groups(tasks, project_id=project["id"])} == staged
    # Tasks: the whole group of a folder, a group, a project; filters combine; an unknown folder has none.
    assert [task["id"] for task in task_module.list_task_views(tasks, folder_id=FOLDER)] == ["CLI-1", "CLI-2"]
    assert [task["id"] for task in task_module.list_task_views(tasks, group_id="OTHER")] == ["OTHER-1"]
    assert {task["group_id"] for task in task_module.list_task_views(tasks, project_id=project["id"])} <= staged
    assert task_module.list_task_views(tasks, folder_id=FOLDER, group_id="OTHER") == []
    assert task_module.list_task_views(tasks, folder_id="fld-unknown") == []
    assert task_module.list_task_groups(tasks, folder_id="fld-unknown") == []
    for bad in ("", "x" * 129, 5):
        caught = refusal(lambda: task_module.list_task_groups(tasks, folder_id=bad))
        assert (caught.code, caught.details["field"]) == ("invalid_request", "folder_id")


def test_the_person_reviews_a_task_without_a_project_in_one_operation(services):
    task = delivered(services)

    changed = task_module.review_task(services.tasks, "T", "request_changes", actor=PERSON, cause=" Rename it. ",
                                      expected_revision=task["revision"])

    assert changed["state"] == "needs_changes"
    rejected, sent_back = [event for event in services.tasks.events(task_id="T")
                           if event["type"] in ("review.rejected", "task.changes_requested")]
    assert (rejected["actor"], rejected["payload"]) == (PERSON, {"attempt": 1, "comment": ""})
    assert (sent_back["actor"], sent_back["cause"]) == (PERSON, "Rename it.")
    services.tasks.transition("T", "start", actor="agent:a")
    services.envelopes.submit_result("T", {"summary": "Renamed."}, actor="agent:a")
    accepted = task_module.review_task(services.tasks, "T", "accept", actor=PERSON,
                                       expected_revision=services.tasks.get_task("T")["revision"])
    assert accepted["state"] == "accepted"
    history = task_module.review_history(services.tasks, "T")
    assert [(item["type"], item["actor"], item.get("attempt")) for item in history] == [
        ("review.rejected", PERSON, 1), ("task.changes_requested", PERSON, None),
        ("review.approved", PERSON, 2), ("task.accepted", PERSON, None)]
    assert history[1]["cause"] == "Rename it."


def test_result_references_of_a_review_reach_the_next_attempt(services):
    task = delivered(services)
    delivered(services, "R")                                            # another task's result, e.g. a reviewer's notes

    task_module.review_task(services.tasks, "T", "request_changes", actor=PERSON, cause="See the notes.",
                            expected_revision=task["revision"], result_refs=["result://R/1", "result://R/1"])
    services.tasks.transition("T", "start", actor="agent:a")

    assert services.envelopes.get_envelope("T")["review_feedback"] == {
        "comment": "", "cause": "See the notes.",
        "result_refs": [{"task_id": "R", "attempt": 1, "result_ref": "result://R/1"}]}
    assert task_module.review_history(services.tasks, "T")[0]["result_refs"] == ["result://R/1"]


def test_a_refused_review_writes_nothing(services):
    task = delivered(services)
    revision = task["revision"]
    head = services.tasks.events()[-1]["seq"]
    review = task_module.review_task
    for call, code, field in [
        (lambda: review(services.tasks, "T", "accept", actor=PERSON, expected_revision=revision - 1), "invalid_state", None),
        (lambda: review(services.tasks, "T", "request_changes", actor=PERSON, cause=" ", expected_revision=revision),
         "invalid_request", "cause"),
        (lambda: review(services.tasks, "T", "reopen", actor=PERSON, cause="x", expected_revision=revision),
         "invalid_request", "action"),
        (lambda: review(services.tasks, "T", "accept", actor=PERSON, expected_revision=True), "invalid_request",
         "expected_revision"),
        (lambda: review(services.tasks, "T", "accept", actor=PERSON, expected_revision=revision,
                        result_refs=["result://T/1"]), "invalid_request", "result_refs"),
        (lambda: review(services.tasks, "T", "request_changes", actor=PERSON, cause="x", expected_revision=revision,
                        result_refs=["result://T/9"]), "invalid_request", "result_refs"),
        (lambda: review(services.tasks, "T", "request_changes", actor=PERSON, cause="x", expected_revision=revision,
                        result_refs=["doc://README.md"]), "invalid_request", "result_refs"),
        (lambda: review(services.tasks, "T", "request_changes", actor=PERSON, cause="x", expected_revision=revision,
                        result_refs=[f"result://T/{i}" for i in range(1, 12)]), "invalid_request", "result_refs"),
        (lambda: review(services.tasks, "NOPE", "accept", actor=PERSON, expected_revision=1), "not_found", None),
    ]:
        caught = refusal(call)
        assert caught.code == code and (field is None or caught.details["field"] == field), caught
    assert services.tasks.events(after=head) == [] and services.tasks.get_task("T")["revision"] == revision
    services.gates.set_task_gate("T", ["review"], actor="user")         # with a gate, accepting is the gate's job
    head = services.tasks.events()[-1]["seq"]
    assert refusal(lambda: review(services.tasks, "T", "accept", actor=PERSON,
                                  expected_revision=services.tasks.get_task("T")["revision"])).code == "invalid_state"
    assert services.tasks.events(after=head) == [] and services.tasks.get_task("T")["state"] == "submitted"


# -------- a result recovered with a person's approval (ORQ-T69) --------
EXECUTOR = "executor:fake_cli"
LONG_DECISION = (("The review keeps the verdict as written and quotes the report " * 5)[:249] + "; "
                 + ("then it lists the six findings in the order of the report " * 3)[:119])        # 370 characters
SYNTHETIC_SECRET = "sk-FAKEsynthetic0123456789ABCDEFGH"


def paused_without_result(services, task_id: str = "T", group: str = "G") -> dict:
    """A task whose executor ran attempt 1 and stopped without a recorded result: paused, still assigned to it."""
    tasks = services.tasks
    if tasks.store.get_group(group) is None:
        tasks.create_group(group, "Group", actor="user", authorized=True)
    tasks.create_task(group, task_id, "Task", actor="user")
    tasks.transition(task_id, "claim", actor=EXECUTOR)
    tasks.transition(task_id, "start", actor=EXECUTOR)
    tasks.transition(task_id, "pause", actor=EXECUTOR, cause="attempt 1 failed")
    return tasks.get_task(task_id)


def candidate(services, task_id: str = "T", attempt: int = 1) -> Path:
    return services.settings.data_dir / "recovered-results" / task_id / f"{attempt}.json"


def test_a_recovered_result_is_recorded_for_the_same_attempt_only_after_the_persons_approval(services):
    import hashlib

    paused_without_result(services)
    asked = services.envelopes.request_recovered_result(
        "T", {"summary": "Reviewed the module.", "decisions": [LONG_DECISION]}, source="the session file of the app")

    assert asked["message"] == 'Complete this request in "Approvals"'
    assert asked["notes"] == ["decisions[0] split in two by the framework, wording unchanged"]
    (item,) = services.user_approvals.pending()
    assert (item["id"], item["kind"], item["state"]) == (asked["approval_id"], "result_recover", "pending")
    assert item["destination"] == {"task_id": "T", "attempt": 1}
    assert item["location"] == {"source": "the session file of the app", "executor": EXECUTOR,
                                "summary": "Reviewed the module."}
    assert item["sha256"] == hashlib.sha256(candidate(services).read_bytes()).hexdigest()
    assert services.tasks.get_task("T")["state"] == "paused"                      # asking changes nothing

    services.user_approvals.decide(asked["approval_id"], "approve")             # the person's click in «Aprobaciones»
    done = services.envelopes.submit_recovered_result("T", approval_id=asked["approval_id"])

    task = services.tasks.get_task("T")
    assert (task["state"], task["attempt"], task["assignee"]) == ("submitted", 1, EXECUTOR)
    assert (done["recovered_by"], done["recovered_from"], done["approval_id"]) == (
        "user:gui", "the session file of the app", asked["approval_id"])
    stored = services.envelopes.get_result("T")
    assert (stored["agent"], stored["attempt"], stored["summary"]) == (EXECUTOR, 1, "Reviewed the module.")
    assert len(stored["decisions"]) == 2 and stored["decisions"][1].startswith("(cont.) ")
    events = services.tasks.events(task_id="T")
    (recovered,) = [event for event in events if event["type"] == "result.recovered"]
    assert (recovered["actor"], recovered["ref"]) == ("user:gui", "result://T/1")
    assert {key: recovered["payload"][key] for key in ("attempt", "agent", "recovered_by", "recovered_from",
                                                         "approval_id")} == {
        "attempt": 1, "agent": EXECUTOR, "recovered_by": "user:gui", "recovered_from": "the session file of the app",
        "approval_id": asked["approval_id"]}
    submitted = [event for event in events if event["type"] == "task.submitted"][-1]
    assert (submitted["actor"], submitted["payload"]["from"], submitted["payload"]["to"]) == (
        "user:gui", "paused", "submitted")
    assert services.user_approvals.peek(asked["approval_id"])["state"] == "consumed"


def test_recording_needs_an_approved_unused_approval_for_this_task_and_this_content(services):
    paused_without_result(services)
    paused_without_result(services, "U")
    ask, record = services.envelopes.request_recovered_result, services.envelopes.submit_recovered_result
    approvals = services.user_approvals

    assert refusal(lambda: record("T", approval_id="no-such-approval")).code == "not_found"
    pending = ask("T", {"summary": "First."}, source="a note")
    caught = refusal(lambda: record("T", approval_id=pending["approval_id"]))
    assert (caught.code, caught.details["reason"]) == ("invalid_state", "approval_not_approved")
    approvals.decide(pending["approval_id"], "reject")
    caught = refusal(lambda: record("T", approval_id=pending["approval_id"]))
    assert (caught.code, caught.details["reason"]) == ("invalid_state", "approval_not_approved")
    other = ask("U", {"summary": "Other task."}, source="a note")
    approvals.decide(other["approval_id"], "approve")
    caught = refusal(lambda: record("T", approval_id=other["approval_id"]))                 # another task
    assert (caught.code, caught.details["reason"]) == ("invalid_state", "approval_mismatch")
    old = ask("T", {"summary": "Old."}, source="a note")
    approvals.decide(old["approval_id"], "approve")
    ask("T", {"summary": "Newer."}, source="a note")                       # the candidate changes: another SHA-256
    caught = refusal(lambda: record("T", approval_id=old["approval_id"]))
    assert (caught.code, caught.details["reason"]) == ("invalid_state", "approval_mismatch")
    secret = approvals.request(kind="secret_send", destination={"task_id": "T", "attempt": 1}, location="task",
                               sha256="e" * 64)
    approvals.decide(secret["id"], "approve")
    assert refusal(lambda: record("T", approval_id=secret["id"])).code == "not_found"      # not a recovery approval
    for task_id in ("T", "U"):
        assert services.tasks.get_task(task_id)["state"] == "paused"
        assert services.envelopes.list_results(task_id) == []
    assert approvals.peek(other["approval_id"])["state"] == "approved"           # a refused use does not spend it

    record("U", approval_id=other["approval_id"])
    caught = refusal(lambda: record("U", approval_id=other["approval_id"]))                 # a second time
    assert caught.code == "invalid_state"
    assert [result["attempt"] for result in services.envelopes.list_results("U")] == [1]


def test_a_recovery_is_asked_only_for_a_paused_task_whose_attempt_ended_without_a_result(services):
    tasks = services.tasks
    tasks.create_group("G", "Group", actor="user", authorized=True)
    tasks.create_task("G", "R", "Running", actor="user")
    tasks.transition("R", "claim", actor=EXECUTOR)
    tasks.transition("R", "start", actor=EXECUTOR)
    delivered(services, "S")
    delivered(services, "A")
    tasks.transition("A", "accept", actor=PERSON)
    for task_id, state in (("R", "running"), ("S", "submitted"), ("A", "accepted")):
        caught = refusal(lambda: services.envelopes.request_recovered_result(task_id, {"summary": "x"}, source="a note"))
        assert (caught.code, caught.details["status"]) == ("invalid_state", state), task_id
    paused_without_result(services)
    with pytest.raises(TypeError):                                          # nobody says who asks: only the person decides
        services.envelopes.request_recovered_result("T", {"summary": "x"}, source="a note", actor=PERSON)
    caught = refusal(lambda: services.envelopes.request_recovered_result(
        "T", {"summary": f"Log in with {SYNTHETIC_SECRET} first."}, source="a note"))
    assert (caught.code, caught.details["reason"], caught.details["secret_types"]) == (
        "invalid_request", "secret_found", ["secret_key"])
    assert SYNTHETIC_SECRET[3:12] not in caught.message + str(caught.details)
    caught = refusal(lambda: services.envelopes.request_recovered_result("T", {"summary": "x"}, source="rejected:1"))
    assert caught.code == "invalid_request"                                 # a stored source takes no result beside it
    caught = refusal(lambda: services.envelopes.request_recovered_result("T", source="rejected:1"))
    assert caught.code == "not_found"                                       # nothing was kept for attempt 1
    assert services.user_approvals.pending() == [] and not (services.settings.data_dir / "recovered-results").exists()


def test_resume_and_submit_stay_with_the_assignee(services):
    paused_without_result(services)
    assert task_module.ASSIGNEE_ONLY == ("start", "pause", "resume", "submit")
    assert "submit_recovered" not in task_module.TRANSITIONS
    caught = refusal(lambda: services.tasks.transition("T", "resume", actor=PERSON))
    assert (caught.code, caught.details["assignee"]) == ("invalid_state", EXECUTOR)
    caught = refusal(lambda: services.tasks.transition("T", "submit_recovered", actor=PERSON))
    assert (caught.code, caught.details["field"]) == ("invalid_request", "action")
    services.tasks.transition("T", "resume", actor=EXECUTOR)
    caught = refusal(lambda: services.envelopes.submit_result("T", {"summary": "Done."}, actor=PERSON))
    assert (caught.code, caught.details["assignee"]) == ("invalid_state", EXECUTOR)
    assert services.tasks.get_task("T")["state"] == "running"


def test_a_source_that_looks_like_a_secret_is_refused_before_anything_is_kept(services):
    """ORQ-T69: the note of where a result came from goes into the approval and the record, so it is checked too."""
    paused_without_result(services)
    caught = refusal(lambda: services.envelopes.request_recovered_result(
        "T", {"summary": "Reviewed the module."}, source=f"pasted with {SYNTHETIC_SECRET}"))
    assert (caught.code, caught.details["field"], caught.details["reason"], caught.details["secret_types"]) == (
        "invalid_request", "source", "secret_found", ["secret_key"])
    assert SYNTHETIC_SECRET[3:12] not in caught.message + str(caught.details)
    assert services.user_approvals.pending() == [] and not (services.settings.data_dir / "recovered-results").exists()
    assert SYNTHETIC_SECRET[3:12] not in str(services.tasks.store.events(limit=500))


def link_out(link: Path, target: Path) -> None:
    """A folder link from ``link`` to ``target``: a symlink, or a junction where Windows refuses symlinks."""
    import os

    target.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


def test_a_link_under_the_store_never_takes_a_kept_file_out_of_the_data_folder(services, tmp_path):
    """ORQ-T69: a symlink or junction under rejected-results or recovered-results is neither written nor read."""
    from multiagent.services.envelopes import keep_rejected_result

    paused_without_result(services)
    data_dir, outside = services.settings.data_dir, tmp_path / "outside"
    link_out(data_dir / "rejected-results" / "T", outside / "rejected")
    link_out(data_dir / "recovered-results" / "T", outside / "recovered")

    kept = keep_rejected_result(data_dir, "T", 1, {"summary": "Reviewed the module."}, agent=EXECUTOR)
    assert (kept["stored"], kept["withheld"]) == (False, "write_failed") and "ref" not in kept
    (outside / "rejected" / "1.json").write_text('{"summary": "Planted outside the store."}', encoding="utf-8")
    caught = refusal(lambda: services.envelopes.request_recovered_result("T", source="rejected:1"))
    assert (caught.code, caught.details["field"]) == ("invalid_request", "source")        # not read through the link
    caught = refusal(lambda: services.envelopes.request_recovered_result(
        "T", {"summary": "Reviewed the module."}, source="a note"))
    assert caught.code == "invalid_request"                                               # not written through it
    assert [item.name for item in outside.rglob("*") if item.is_file()] == ["1.json"]     # only the planted file
    assert services.user_approvals.pending() == [] and services.tasks.get_task("T")["state"] == "paused"
