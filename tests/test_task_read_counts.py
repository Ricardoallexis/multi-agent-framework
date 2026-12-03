# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The task graph is read once per operation (RND-T04): counts, not times, and the same views as before."""
from __future__ import annotations

import copy
import hashlib
import json
import random
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

from multiagent.config import Settings
from multiagent.db.database import Database
from multiagent.db.task_store import TaskStore
from multiagent.services import ApplicationServices, ServiceError
from multiagent.services.tasks import TaskServices
from multiagent.tasks import graph, labels


def make_tasks(tmp_path: Path):
    return make_services(tmp_path).tasks


def make_services(tmp_path: Path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False,
                        gemini_api_key="", openai_api_key="", openai_enabled=False)
    return ApplicationServices.create(settings, dry_run=True)


@pytest.fixture
def tasks(tmp_path: Path):
    return make_tasks(tmp_path)


@contextmanager
def counted():
    """Count connection leases (``Database.connect``, ``tx`` included) and reads of the whole task table.

    A lease is the unit that matters: with reused connections a warm operation opens no new SQLite handle at all.
    """
    opened = [0]
    reads = [0]
    original_connect = Database.connect
    original_list = TaskStore.list_tasks

    def connect(self, *args, **kwargs):
        opened[0] += 1
        return original_connect(self, *args, **kwargs)

    def list_tasks(self, *args, **kwargs):
        reads[0] += 1
        return original_list(self, *args, **kwargs)

    with patch.object(Database, "connect", connect), patch.object(TaskStore, "list_tasks", list_tasks):
        yield opened, reads


def fill(tasks, count: int, *, group: str = "G") -> None:
    """A layered graph: every task after the fifth waits for the one five places before it."""
    tasks.create_group(group, "Group", actor="user", authorized=True)
    for i in range(count):
        deps = [f"T{i - 5:04d}"] if i >= 5 else []
        tasks.create_task(group, f"T{i:04d}", f"Task {i}", actor="user", depends_on=deps)


@pytest.mark.parametrize("count", [10, 300])
def test_reading_operations_open_one_connection_and_read_the_task_table_once(tmp_path, count):
    tasks = make_tasks(tmp_path)
    fill(tasks, count)
    middle = f"T{count // 2:04d}"
    for name, call in (("list_tasks", lambda: tasks.list_tasks(group_id="G")),
                       ("get_task", lambda: tasks.get_task(middle)),
                       ("get_group", lambda: tasks.get_group("G")),
                       ("list_groups", lambda: tasks.list_groups()),
                       ("ready_tasks", lambda: tasks.ready_tasks())):
        with counted() as (opened, reads):
            call()
        # One task is read from its own rows and its neighbours': the table is not read at all.
        assert (name, opened[0], reads[0]) == (name, 1, 0 if name == "get_task" else 1)


def test_list_groups_reads_the_graph_once_for_many_groups(tmp_path):
    tasks = make_tasks(tmp_path)
    for index in range(6):
        tasks.create_group(f"G{index}", f"Group {index}", actor="user", authorized=True)
        for n in range(3):
            tasks.create_task(f"G{index}", f"G{index}-T{n}", "t", actor="user")
    with counted() as (opened, reads):
        groups = tasks.list_groups()
    assert len(groups) == 6 and all(group["counts"] == {"ready": 3} for group in groups)
    assert (opened[0], reads[0]) == (1, 1)


@pytest.mark.parametrize("count", [10, 300])
def test_create_task_reads_the_task_table_at_most_once(tmp_path, count):
    tasks = make_tasks(tmp_path)
    fill(tasks, count)
    with counted() as (opened, reads):
        tasks.create_task("G", "NEW", "New", actor="user", depends_on=[f"T{count - 1:04d}"])
    assert reads[0] <= 1
    assert opened[0] == 1


@pytest.mark.parametrize("count", [10, 300])
def test_every_transition_reads_the_task_table_at_most_twice(tmp_path, count, monkeypatch):
    # The plan auto-advance that follows an accept runs after the commit and is not part of the transition.
    monkeypatch.setattr("multiagent.services.plan_autoadvance.notify_task_accepted", lambda *args, **kwargs: None)
    tasks = make_tasks(tmp_path)
    fill(tasks, count)
    for action in ("claim", "start", "submit", "accept"):
        with counted() as (opened, reads):
            tasks.transition("T0000", action, actor="user" if action == "accept" else "agent:a")
        assert (action, reads[0] <= 2, opened[0]) == (action, True, 1)
    # The accepted task released its dependent: the read after the change is what tells it.
    assert tasks.get_task("T0005")["status"] == "ready"


@pytest.mark.parametrize("count", [10, 300])
@pytest.mark.parametrize("operation", ["transition", "submit_result", "close"])
def test_activity_submission_reads_the_task_table_at_most_twice(tmp_path, count, operation):
    services = make_services(tmp_path)
    tasks = services.tasks
    fill(tasks, count)
    plan = {"schema": "maf.project-template/1", "id": "sample", "title": "Sample",
            "stages": [{"code": "STG", "title": "Stage", "tasks": [{"id": "T01", "title": "Work"}]}]}
    planned = services.projects.plan(plan, key="sample")
    services.projects.create(plan, key="sample", plan_sha256=planned["plan_sha256"], actor="user:operator")
    activity_id = services.activities.start("sample", "Review", actor="user:operator")["id"]
    last_seq = tasks.events(limit=1000)[-1]["seq"]

    with counted() as (opened, reads):
        if operation == "transition":
            view = tasks.transition(activity_id, "submit", actor="user:operator")
        elif operation == "submit_result":
            view = services.envelopes.submit_result(activity_id, {"summary": "Done."},
                                                    actor="user:operator")["task"]
        else:
            view = services.activities.close(activity_id, "Done.", actor="user:operator")

    assert view["status"] == "accepted" and view["state"] == "accepted"
    persisted = tasks.get_task(activity_id)
    if operation == "close":
        for field in ("revision", "status", "state"):
            assert view[field] == persisted[field]
        assert view["label"]["key"] == persisted["label"]["key"] == "done"
    else:
        assert view == persisted
    events = tasks.events(after=last_seq)
    expected = (["task.submitted", "task.accepted"] if operation == "transition" else
                ["task.submitted", "result.submitted", "task.accepted"])
    assert [event["type"] for event in events] == expected
    assert events[-1]["cause"] == "activity_closed"
    assert not any(event["type"] == "task.ready" for event in events)
    assert (reads[0] <= 2, opened[0]) == (True, 1)


def test_close_returns_the_complete_activity_view_and_duplicate_skips_refresh(tmp_path, monkeypatch):
    services = make_services(tmp_path)
    plan = {"schema": "maf.project-template/1", "id": "sample", "title": "Sample",
            "stages": [{"code": "STG", "title": "Stage", "tasks": [{"id": "T01", "title": "Work"}]}]}
    planned = services.projects.plan(plan, key="sample")
    services.projects.create(plan, key="sample", plan_sha256=planned["plan_sha256"], actor="user:operator")
    activity_id = services.activities.start("sample", "Review", actor="user:operator")["id"]
    session_id = "claude:00000000-0000-0000-0000-000000000001"
    services.projects.link_session(activity_id, session_id, actor="user:operator")
    refreshed = []
    monkeypatch.setattr(services.envelopes, "_refresh_after_attempt", refreshed.append)

    first = services.activities.close(activity_id, "Done.", actor="user:operator")
    assert first == services.activities.list("sample")[0]
    assert first["summary"] == "Done."
    assert [session["session_id"] for session in first["sessions"]] == [session_id]
    assert first["assignee_info"]["kind"] == "user"
    assert first["label"]["key"] == "done"
    assert first["closed_at"] is not None
    assert first["revision"] == services.tasks.get_task(activity_id)["revision"]
    assert refreshed == [activity_id]

    def unexpected_view(*args, **kwargs):
        raise AssertionError("A duplicate close must not build a task view")

    monkeypatch.setattr(services.tasks, "_task_view", unexpected_view)
    duplicate = services.activities.close(activity_id, "Done.", actor="user:operator")
    assert duplicate == first
    assert refreshed == [activity_id]


def test_close_refreshes_enabled_context_once_after_commit(tmp_path, monkeypatch):
    services = make_services(tmp_path)
    plan = {"schema": "maf.project-template/1", "id": "sample", "title": "Sample",
            "stages": [{"code": "STG", "title": "Stage", "tasks": [{"id": "T01", "title": "Work"}]}]}
    planned = services.projects.plan(plan, key="sample")
    services.projects.create(plan, key="sample", plan_sha256=planned["plan_sha256"], actor="user:operator")
    activity_id = services.activities.start("sample", "Review", actor="user:operator")["id"]
    monkeypatch.setattr(services.envelopes, "_task_context_settings", lambda: object())
    observed = []

    def refresh(task_id):
        result = services.envelopes.get_result(task_id)
        observed.append((task_id, result["summary"], services.tasks.get_task(task_id)["state"]))

    monkeypatch.setattr(services.envelopes, "refresh_task_context", refresh)
    view = services.activities.close(activity_id, "Done.", actor="user:operator")
    assert observed == [(activity_id, "Done.", "accepted")]
    assert view == services.activities.list("sample")[0]
    assert view["summary"] == "Done."
    assert view["sessions"] == []
    assert view["assignee_info"]["kind"] == "user"
    assert view["label"]["key"] == "done"
    assert view["closed_at"] is not None


@pytest.mark.parametrize("gate_scope", ["task", "group"])
@pytest.mark.parametrize("operation", ["transition", "submit_result", "close"])
def test_activity_gate_rolls_back_submission(tmp_path, gate_scope, operation):
    services = make_services(tmp_path)
    tasks = services.tasks
    plan = {"schema": "maf.project-template/1", "id": "sample", "title": "Sample",
            "stages": [{"code": "STG", "title": "Stage", "tasks": [{"id": "T01", "title": "Work"}]}]}
    planned = services.projects.plan(plan, key="sample")
    services.projects.create(plan, key="sample", plan_sha256=planned["plan_sha256"], actor="user:operator")
    activity_id = services.activities.start("sample", "Review", actor="user:operator")["id"]
    with tasks.store.transaction() as conn:
        if gate_scope == "task":
            conn.execute("UPDATE tasks SET gate_json=? WHERE id=?", ('["review"]', activity_id))
        else:
            conn.execute("UPDATE task_groups SET default_gate_json=? WHERE id=?", ('["review"]', "sample-ACT"))
    last_seq = tasks.events()[-1]["seq"]

    with pytest.raises(ServiceError) as caught:
        if operation == "transition":
            tasks.transition(activity_id, "submit", actor="user:operator")
        elif operation == "submit_result":
            services.envelopes.submit_result(activity_id, {"summary": "Done."}, actor="user:operator")
        else:
            services.activities.close(activity_id, "Done.", actor="user:operator")

    assert caught.value.status == 409
    assert tasks.get_task(activity_id)["state"] == "running"
    assert tasks.events(after=last_seq) == []
    if operation != "transition":
        with pytest.raises(ServiceError) as missing:
            services.envelopes.get_result(activity_id)
        assert missing.value.status == 404


def test_activity_submit_without_auto_accept_keeps_the_final_read(tmp_path):
    services = make_services(tmp_path)
    plan = {"schema": "maf.project-template/1", "id": "sample", "title": "Sample",
            "stages": [{"code": "STG", "title": "Stage", "tasks": [{"id": "T01", "title": "Work"}]}]}
    planned = services.projects.plan(plan, key="sample")
    services.projects.create(plan, key="sample", plan_sha256=planned["plan_sha256"], actor="user:operator")
    activity_id = services.activities.start("sample", "Review", actor="user:operator")["id"]

    with counted() as (opened, reads):
        with services.tasks.store.transaction() as conn:
            view = services.tasks._apply(conn, activity_id, "submit", actor="user:operator", auto_accept=False)

    assert (opened[0], reads[0]) == (1, 2)
    assert view["status"] == "submitted" and view["state"] == "submitted"


def test_activity_submit_rejects_return_read_with_auto_accept(tmp_path):
    services = make_services(tmp_path)
    plan = {"schema": "maf.project-template/1", "id": "sample", "title": "Sample",
            "stages": [{"code": "STG", "title": "Stage", "tasks": [{"id": "T01", "title": "Work"}]}]}
    planned = services.projects.plan(plan, key="sample")
    services.projects.create(plan, key="sample", plan_sha256=planned["plan_sha256"], actor="user:operator")
    activity_id = services.activities.start("sample", "Review", actor="user:operator")["id"]

    with pytest.raises(ValueError, match="_return_read requires auto_accept=False"):
        with services.tasks.store.transaction() as conn:
            services.tasks._apply(conn, activity_id, "submit", actor="user:operator", _return_read=True)

    assert services.tasks.get_task(activity_id)["state"] == "running"


def test_dependency_edits_read_the_task_table_at_most_twice_or_thrice(tmp_path):
    tasks = make_tasks(tmp_path)
    fill(tasks, 12)
    with counted() as (_, reads):
        tasks.remove_dependency("T0005", "T0000", actor="user")
    assert reads[0] <= 2
    assert tasks.get_task("T0005")["status"] == "ready"


class Indexes:
    """The edge indexes built while an operation runs, to add up the edges its questions looked at."""

    def __init__(self):
        self.built: list[graph.EdgeIndex] = []

    @property
    def visited(self) -> int:
        return sum(index.visited for index in self.built)


@contextmanager
def watching_indexes():
    seen = Indexes()
    original = graph.EdgeIndex.__init__

    def init(self, dependencies):
        original(self, dependencies)
        seen.built.append(self)

    with patch.object(graph.EdgeIndex, "__init__", init):
        yield seen


def edges_visited(tmp_path: Path, count: int, operation: str) -> tuple[int, int]:
    tasks = make_tasks(tmp_path / f"n{count}")
    fill(tasks, count)
    with watching_indexes() as seen:
        if operation == "list_tasks":
            tasks.list_tasks(group_id="G")
        else:
            tasks.list_groups()
    return seen.visited, count + (count - 5)


@pytest.mark.parametrize("operation", ["list_tasks", "list_groups"])
def test_edge_comparisons_grow_with_tasks_plus_edges_not_with_their_product(tmp_path, operation):
    small, small_size = edges_visited(tmp_path, 100, operation)
    large, large_size = edges_visited(tmp_path, 400, operation)
    assert small > 0
    # Four times the graph: a product would be sixteen times the work; a sum stays near four.
    assert large / small <= 1.5 * large_size / small_size


# ------------------------------------------------------------------ equivalence with the pure functions


def reference(tasks: TaskServices) -> dict[str, dict]:
    """What each view must say, from the rows and the pure functions that stay in the repository."""
    with tasks.store.db.connect() as conn:
        rows = {task["id"]: task for task in tasks.store.list_tasks(conn=conn)}
        native = tasks.store.dependencies(conn=conn)
        legacy = tasks.store.legacy_release_dependencies(conn=conn)
        context = tasks._release_context(conn)
    states = {task_id: task["state"] for task_id, task in rows.items()}
    expected = {}
    for task_id, task in rows.items():
        release_edges = [TaskServices._release_edge_view(edge, rows, states, context)
                         for edge in legacy if edge["task_id"] == task_id]
        blockers = graph.blockers(task_id, states, native) + [edge for edge in release_edges if not edge["satisfied"]]
        status = states[task_id]
        if status == "open":
            status = "blocked" if blockers else "ready"
        own = [dep for dep in native if dep["task_id"] == task_id]
        expected[task_id] = {
            "status": status,
            "blockers": blockers,
            "depends_on": [{"task_id": dep["depends_on_id"], "requires": dep["requires"],
                            "satisfied": graph.is_satisfied(dep["requires"], states.get(dep["depends_on_id"]))}
                           for dep in own],
            "dependents": list(dict.fromkeys(graph.dependents(task_id, native) +
                                             [edge["task_id"] for edge in legacy
                                              if edge["depends_on_id"] == task_id])),
            "release_dependencies": release_edges,
            "group_id": task["group_id"],
        }
    return expected


def test_list_filters_skip_blocker_work_for_discarded_tasks(tmp_path):
    tasks = make_tasks(tmp_path)
    for group_id, authorized in (("G1", True), ("G2", True), ("H", False)):
        tasks.create_group(group_id, group_id, actor="user", authorized=authorized)
    for group_id, task_id, dependencies in (("G1", "G1-READY", ()),
                                            ("G1", "G1-BLOCKED", ("G1-READY",)),
                                            ("G1", "G1-ACCEPTED", ()),
                                            ("G1", "G1-CANCELLED", ()),
                                            ("G1", "G1-ASSIGNED", ()),
                                            ("G1", "G1-ACTIVITY", ()),
                                            ("G2", "G2-BASE", ()),
                                            ("G2", "G2-OPEN", ("G2-BASE",)),
                                            ("H", "H-BASE", ()),
                                            ("H", "H-OPEN", ("H-BASE",))):
        tasks.create_task(group_id, task_id, task_id, actor="user", depends_on=dependencies)
    for action in ("claim", "start", "submit", "accept"):
        tasks.transition("G1-ACCEPTED", action, actor="user" if action == "accept" else "agent:a")
    tasks.transition("G1-CANCELLED", "cancel", actor="user")
    tasks.transition("G1-ASSIGNED", "claim", actor="agent:a")
    with tasks.store.transaction() as conn:
        conn.execute("UPDATE tasks SET kind='activity' WHERE id='G1-ACTIVITY'")

    expected = reference(tasks)
    baseline = tasks.list_tasks()
    assert [view["id"] for view in baseline] == list(expected)
    for view in baseline:
        for field in ("status", "blockers", "depends_on", "dependents", "release_dependencies", "group_id"):
            assert view[field] == expected[view["id"]][field], (view["id"], field)
    rows = {view["id"]: view for view in baseline}
    dependencies = tasks.store.dependencies()
    original_own = graph.EdgeIndex.own
    original_blockers = TaskServices._blockers

    cases = (({"group_id": "G1"}, {view["id"] for view in baseline if view["group_id"] == "G1"}),
             ({"group_id": "MISSING"}, set()),
             ({"group_id": "G1", "status": "blocked"}, {"G1-READY", "G1-BLOCKED", "G1-ACTIVITY"}),
             ({"group_id": "G1", "status": "ready", "assignee": ""},
              {"G1-READY", "G1-BLOCKED", "G1-ACTIVITY"}),
             ({"assignee": "agent:a"}, {"G1-ASSIGNED", "G1-ACCEPTED"}),
             ({"status": "accepted"}, {"G1-ACCEPTED"}),
             ({"status": "cancelled"}, {"G1-CANCELLED"}),
             ({"status": "blocked"}, {task_id for task_id, view in rows.items() if view["state"] == "open"}),
             ({"status": "ready"}, {task_id for task_id, view in rows.items() if view["state"] == "open"}),
             ({"authorized_only": True}, {"G1-READY", "G1-BLOCKED", "G2-BASE", "G2-OPEN"}))
    for filters, work_ids in cases:
        own_calls: list[str] = []
        blocker_calls: list[str] = []

        def own(index, task_id):
            own_calls.append(task_id)
            return original_own(index, task_id)

        def blockers(cls, task_id, *args):
            blocker_calls.append(task_id)
            return original_blockers(task_id, *args)

        with patch.object(graph.EdgeIndex, "own", own), patch.object(TaskServices, "_blockers", classmethod(blockers)):
            with watching_indexes() as seen:
                if filters.get("authorized_only"):
                    with tasks.store.db.connect() as conn:
                        actual = tasks._list_views(conn, status="ready", authorized_only=True)
                else:
                    actual = tasks.list_tasks(**filters)

        selected_status = "ready" if filters.get("authorized_only") else filters.get("status")
        wanted = [view for view in baseline
                  if (filters.get("group_id") is None or view["group_id"] == filters["group_id"])
                  and (filters.get("assignee") is None or view["assignee"] == filters["assignee"])
                  and (selected_status is None or expected[view["id"]]["status"] == selected_status)
                  and (not filters.get("authorized_only") or view["group_id"] != "H" and view["kind"] != "activity")]
        assert actual == wanted
        assert [view["id"] for view in actual] == [view["id"] for view in wanted]
        assert own_calls == blocker_calls == [view["id"] for view in baseline if view["id"] in work_ids]
        viewed_ids = {view["id"] for view in actual}
        expected_visits = sum(dep["task_id"] in work_ids for dep in dependencies)
        expected_visits += sum(dep["depends_on_id"] in viewed_ids for dep in dependencies)
        assert seen.visited == expected_visits
        if (not work_ids or filters.get("assignee") == "agent:a"
                or filters.get("status") in ("accepted", "cancelled")):
            assert seen.visited == 0
        elif filters.get("group_id") == "G1":
            assert seen.visited > 0


def test_cold_views_reuse_each_tasks_edges_and_label_data(tmp_path):
    tasks = make_tasks(tmp_path)
    fill(tasks, 100)
    tasks.create_task("G", "CONT", "Continuous", actor="user", continuity={"checkpoint": "saved"})
    tasks.add_release_dependency("T0099", "T0000", actor="user", source_ref="doc://fixtures/release.md")
    waiting = tasks.get_task("T0001")
    tasks.set_wait("T0001", who="user", question="Proceed?", actor="user",
                   expected_revision=waiting["revision"])
    expected = reference(tasks)

    own_calls: list[str] = []
    load_calls = [0]
    original_own = graph.EdgeIndex.own
    original_load = labels._load

    def own(index, task_id):
        own_calls.append(task_id)
        return original_own(index, task_id)

    def load():
        load_calls[0] += 1
        return original_load()

    with patch.object(graph.EdgeIndex, "own", own), patch.object(labels, "_load", load):
        listed = tasks.list_tasks()
    assert own_calls == list(expected)
    assert load_calls[0] == len(listed)
    for view in listed:
        for field, value in expected[view["id"]].items():
            assert view[field] == value
    assert listed[-1]["continuity"] == {"checkpoint": "saved"}
    assert next(view for view in listed if view["id"] == "T0001")["waiting"]["question"] == "Proceed?"

    own_calls.clear()
    load_calls[0] = 0
    with patch.object(graph.EdgeIndex, "own", own), patch.object(labels, "_load", load):
        ready = tasks.ready_tasks()
    assert own_calls == list(expected)
    assert load_calls[0] == len(ready)
    assert [view["id"] for view in ready] == [task_id for task_id, want in expected.items()
                                               if want["status"] == "ready"]
    for view in ready:
        for field, value in expected[view["id"]].items():
            assert view[field] == value
    assert next(view for view in ready if view["id"] == "CONT")["continuity"] == {"checkpoint": "saved"}
    assert next(view for view in ready if view["id"] == "T0001")["waiting"]["question"] == "Proceed?"


def test_empty_task_json_values_skip_parser_and_remain_independent(tmp_path):
    tasks = make_tasks(tmp_path)
    fill(tasks, 2)
    original_loads = json.loads
    parsed: list[str] = []

    def loads(value, *args, **kwargs):
        parsed.append(value)
        return original_loads(value, *args, **kwargs)

    with patch("multiagent.db.task_store.json.loads", loads):
        first = tasks.store.get_task("T0000")
        second = tasks.store.get_task("T0001")
    assert "[]" not in parsed and "{}" not in parsed
    for key in ("requirements", "file_scope", "exclusive_resources", "gate", "execution",
                "lock_policy", "waiting"):
        assert first[key] == second[key]
        assert first[key] is not second[key]


def test_views_of_one_listing_share_no_containers(tmp_path):
    tasks = make_tasks(tmp_path)
    fill(tasks, 12)
    tasks.add_release_dependency("T0011", "T0000", actor="user", source_ref="doc://fixtures/release.md")
    listed = tasks.list_tasks()
    before = copy.deepcopy(listed)
    for value in listed[0].values():
        if isinstance(value, list):
            value.append("changed")
        elif isinstance(value, dict):
            value["changed"] = True
    assert listed[1:] == before[1:]
    assert tasks.list_tasks() == before


def test_ready_tasks_leave_out_the_tasks_of_an_unauthorized_group(tmp_path):
    tasks = make_tasks(tmp_path)
    fill(tasks, 6)
    tasks.create_group("H", "Held", actor="user", authorized=False)
    tasks.create_task("H", "H0000", "Held task", actor="user")
    first = ["T0000", "T0001", "T0002", "T0003", "T0004"]
    assert [view["id"] for view in tasks.list_tasks(status="ready")] == first + ["H0000"]
    assert [view["id"] for view in tasks.ready_tasks()] == first
    assert tasks.ready_tasks(group_id="H") == []


def check_views(tasks: TaskServices) -> None:
    expected = reference(tasks)
    listed = tasks.list_tasks()
    assert [view["id"] for view in listed] == list(expected)
    for view in listed:
        want = expected[view["id"]]
        for field in ("status", "blockers", "depends_on", "dependents", "release_dependencies", "group_id"):
            assert view[field] == want[field], (view["id"], field)
        assert view == tasks.get_task(view["id"])
    for status in ("blocked", "ready", "claimed", "submitted", "accepted"):
        assert [v["id"] for v in tasks.list_tasks(status=status)] == [t for t, w in expected.items()
                                                                       if w["status"] == status]
    for group in tasks.list_groups():
        counts: dict[str, int] = {}
        for want in expected.values():
            if want["group_id"] == group["id"]:
                counts[want["status"]] = counts.get(want["status"], 0) + 1
        assert group["counts"] == counts
        assert tasks.get_group(group["id"]) == group


def random_graph(tasks: TaskServices, seed: int) -> list[str]:
    """Tasks in three groups, native edges of both kinds, release edges, and a group with a release mode."""
    rng = random.Random(seed)
    for group in ("A", "B", "R"):
        tasks.create_group(group, f"Group {group}", actor="user", authorized=True)
    order: list[str] = []
    for i in range(36):
        group = rng.choice(("A", "B", "R"))
        wanted = rng.sample(order, k=min(len(order), rng.choice((0, 0, 1, 1, 2, 3)))) if order else []
        deps = [{"task_id": dep, "requires": rng.choice(("accepted", "submitted"))} for dep in wanted]
        task_id = f"T{i:02d}"
        tasks.create_task(group, task_id, f"Task {i}", actor="user", depends_on=deps)
        order.append(task_id)
    tasks.set_release_mode("R", "terminada", actor="user")
    tasks.set_release_mode("B", "probada", actor="user")
    pairs = {(dep["task_id"], dep["depends_on_id"]) for dep in tasks.store.dependencies()}
    added = 0
    while added < 8:
        later, earlier = sorted(rng.sample(range(len(order)), 2), reverse=True)
        pair = (order[later], order[earlier])
        if pair in pairs:
            continue
        pairs.add(pair)
        tasks.add_release_dependency(pair[0], pair[1], actor="user", source_ref="doc://fixtures/edge.md")
        added += 1
    return order


def ready_events_after(tasks: TaskServices, seq: int) -> list[str]:
    return [event["task_id"] for event in tasks.events(after=seq, limit=1000) if event["type"] == "task.ready"]


@pytest.mark.parametrize("seed", [1, 7, 2026])
def test_views_states_and_ready_events_are_the_ones_the_pure_functions_give(tmp_path, seed):
    tasks = make_tasks(tmp_path)
    order = random_graph(tasks, seed)
    rng = random.Random(seed + 1)
    check_views(tasks)
    path = ("claim", "start", "submit", "accept")
    for _ in range(40):
        ready = [view["id"] for view in tasks.list_tasks(status="ready")]
        if not ready:
            break
        task_id = rng.choice(ready)
        for action in path[:rng.randint(1, 4)]:
            before = {t: w["status"] for t, w in reference(tasks).items()}
            last = tasks.events(limit=1000)[-1]["seq"]
            tasks.transition(task_id, action, actor="user" if action == "accept" else "agent:a")
            after = {t: w["status"] for t, w in reference(tasks).items()}
            expected = [t for t in order if before[t] == "blocked" and after[t] == "ready"]
            assert ready_events_after(tasks, last) == expected
        if rng.random() < 0.4:
            fact = {"delivery_ref": "doc://fixtures/delivery.md", "delivery_sha256": "a" * 64,
                    "has_patch": False, "patchset_sha256": ""}
            try:
                tasks.record_delivery_fact(task_id, actor="user", **fact)
            except ServiceError:
                pass
        check_views(tasks)
    dependency = next(dep for dep in tasks.store.dependencies())
    before = {t: w["status"] for t, w in reference(tasks).items()}
    last = tasks.events(limit=1000)[-1]["seq"]
    tasks.remove_dependency(dependency["task_id"], dependency["depends_on_id"], actor="user")
    after = {t: w["status"] for t, w in reference(tasks).items()}
    assert ready_events_after(tasks, last) == [t for t in order if before[t] == "blocked" and after[t] == "ready"]
    check_views(tasks)


def test_the_listed_provenance_is_the_one_of_each_task(tmp_path):
    tasks = make_tasks(tmp_path)
    data = {"groups": [{"id": "G", "title": "Imported", "authorized": True}],
            "tasks": [{"id": f"G-T0{i}", "group_id": "G", "title": f"T{i}", "state": "open",
                       "source_id": f"T0{i}", "source_state": "open", "file_scope": []} for i in (1, 2)],
            "dependencies": []}
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    tasks.import_snapshot(data, actor="user", source_key="rnd:t04", source_ref="fixture://rnd/t04",
                          snapshot_sha256=hashlib.sha256(canonical.encode()).hexdigest())
    tasks.create_task("G", "PLAIN", "Plain", actor="user")
    listed = {view["id"]: view for view in tasks.list_tasks()}
    assert listed["G-T01"]["provenance"]["source_ref"] == "fixture://rnd/t04"
    assert "provenance" not in listed["PLAIN"]
    for task_id, view in listed.items():
        assert view == tasks.get_task(task_id)
    assert tasks.get_group("G")["provenance"]["source_key"] == "rnd:t04"
