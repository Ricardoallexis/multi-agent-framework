# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Envelope services: context, envelopes, blobs, results and cursors (ORQ-T25)."""
from __future__ import annotations

import base64
import ctypes
import hashlib
import os
import subprocess
from pathlib import Path

import pytest

from multiagent.config import Settings
from multiagent.services import ApplicationServices, EnvelopeServices, ServiceError
from multiagent.services import envelopes as envelope_module
from multiagent.tasks.envelopes import TASK_ENVELOPE_FIELDS, TASK_RESULT_FIELDS, canonical_json, task_envelope_sha256

PATCH = b"diff --git a/src/a.py b/src/a.py\n+print('a')\n"


def make_services(local: Path) -> ApplicationServices:
    local.mkdir(parents=True, exist_ok=True)
    settings = Settings(_env_file=None, local_dir=local, worker_enabled=False,
                        gemini_api_key="", openai_api_key="", openai_enabled=False)
    return ApplicationServices.create(settings, dry_run=True)


@pytest.fixture
def services(tmp_path: Path) -> ApplicationServices:
    services = make_services(tmp_path / "local")
    services.tasks.create_group("G", "Group", actor="user", authorized=True)
    services.tasks.create_task("G", "A", "Task A", actor="user", objective="Build A", file_scope=["src/a.py"])
    services.tasks.create_task("G", "B", "Task B", actor="user", depends_on=["A"], file_scope=["src/b.py"])
    return services


def error(call) -> ServiceError:
    with pytest.raises(ServiceError) as caught:
        call()
    return caught.value


def start(services, task_id: str = "A", agent: str = "agent:a") -> None:
    for action in ("claim", "start"):
        services.tasks.transition(task_id, action, actor=agent)


def patch_result(services, summary: str = "Built A.") -> dict:
    blob = services.envelopes.put_blob(PATCH, actor="agent:a", media_type="text/x-patch")
    return {"summary": summary, "patch": {"blob": f"sha256:{blob['sha256']}", "files": ["src/a.py"]}}


def event_types(services, after: int = 0) -> list[str]:
    return [event["type"] for event in services.tasks.events(after=after)]


def head(services) -> int:
    return services.envelopes.get_cursor("probe")["head"]


def test_the_service_is_part_of_the_facade(services):
    assert isinstance(services.envelopes, EnvelopeServices)


# -------- task context --------
def test_set_task_context_changes_only_given_fields_bumps_revision_and_emits_an_event(services):
    env = services.envelopes
    before = services.tasks.get_task("B")["revision"]
    task = env.set_task_context("B", actor="user", base_commit="abc1234",
                                context_refs=["doc://README.md", "doc://README.md", "report://r1"],
                                constraints=["no push"])
    assert task["revision"] == before + 1
    assert (task["base_commit"], task["context_refs"], task["constraints"]) == (
        "abc1234", ["doc://README.md", "report://r1"], ["no push"])
    task = env.set_task_context("B", actor="user", constraints=[])
    assert task["base_commit"] == "abc1234" and task["context_refs"] == ["doc://README.md", "report://r1"]
    assert task["constraints"] == []
    last = services.tasks.events(after=0)[-1]
    assert (last["type"], last["task_id"], last["payload"]) == ("task.context_updated", "B", {"fields": ["constraints"]})


@pytest.mark.parametrize(("kwargs", "field"), [
    ({}, "context"),
    ({"base_commit": "HEAD"}, "base_commit"),
    ({"context_refs": "doc://README.md"}, "context_refs"),
    ({"context_refs": ["http://example.com/x"]}, "context_refs"),
    ({"context_refs": ["doc:///etc/passwd"]}, "context_refs"),
    ({"context_refs": [f"doc://d{i}.md" for i in range(21)]}, "context_refs"),
    ({"constraints": ["x" * 201]}, "constraints"),
    ({"constraints": [f"c{i}" for i in range(21)]}, "constraints"),
])
def test_set_task_context_rejects_invalid_input_without_changes(services, kwargs, field):
    seq = head(services)
    caught = error(lambda: services.envelopes.set_task_context("B", actor="user", **kwargs))
    assert (caught.code, caught.details["field"]) == ("invalid_request", field)
    assert head(services) == seq


def test_set_task_context_on_missing_or_closed_tasks(services):
    env = services.envelopes
    assert error(lambda: env.set_task_context("NOPE", actor="user", constraints=[])).code == "not_found"
    services.tasks.transition("B", "cancel", actor="user")
    caught = error(lambda: env.set_task_context("B", actor="user", constraints=[]))
    assert (caught.code, caught.details["status"]) == ("invalid_state", "cancelled")
    start(services)                                   # an open, claimed or running task can change
    assert env.set_task_context("A", actor="user", constraints=["c"])["constraints"] == ["c"]
    services.tasks.transition("A", "submit", actor="agent:a")
    with services.tasks.store.transaction() as conn:  # as run_gate does while its checks run
        services.tasks._apply(conn, "A", "gate_start", actor="user", gate=True, event="gate.started")
    caught = error(lambda: env.set_task_context("A", actor="user", constraints=[]))
    assert (caught.code, caught.details["status"]) == ("invalid_state", "validating")


# -------- envelope --------
def test_envelope_carries_dependencies_by_reference_and_the_task_context(services):
    env = services.envelopes
    env.set_task_context("B", actor="user", base_commit="abc1234", context_refs=["doc://docs/TASKS.md"],
                         constraints=["no push"])
    services.gates.set_group_gate("G", ["tests"], actor="user")
    envelope = env.get_envelope("B")
    assert tuple(envelope) == TASK_ENVELOPE_FIELDS
    assert envelope["objective"] == "Task B"              # no objective: the title
    assert envelope["status"] == "blocked" and envelope["assignee"] is None and envelope["attempt"] == 0
    assert envelope["depends_on"] == [{"task_id": "A", "requires": "accepted", "status": "ready"}]
    assert envelope["artifact_refs"] == [] and envelope["gate"] == ["command:test"]
    assert (envelope["base_commit"], envelope["context_refs"], envelope["constraints"]) == (
        "abc1234", ["doc://docs/TASKS.md"], ["no push"])
    assert envelope["file_scope"] == ["src/b.py"] and envelope["events_after"] == head(services)

    start(services)
    result = patch_result(services)
    env.submit_result("A", result, actor="agent:a")
    envelope = env.get_envelope("B")
    assert envelope["depends_on"] == [{"task_id": "A", "requires": "accepted", "status": "submitted",
                                       "result_ref": "result://A/1"}]
    assert envelope["artifact_refs"] == [f"blob:{result['patch']['blob']}"]
    assert PATCH.decode() not in str(envelope)             # by reference, never by content


def test_envelope_known_hash_answers_unchanged_until_something_happens(services):
    env = services.envelopes
    envelope = env.get_envelope("A")
    digest = task_envelope_sha256(envelope)
    assert env.get_envelope("A", known_hash=digest) == {"unchanged": True, "hash": digest,
                                                        "revision": envelope["revision"]}
    assert env.get_envelope("A", known_hash="0" * 64) == envelope
    services.tasks.transition("A", "claim", actor="agent:a")
    changed = env.get_envelope("A", known_hash=digest)
    assert "unchanged" not in changed and changed["status"] == "claimed"


def test_known_hash_survives_events_of_other_tasks(services):
    env = services.envelopes
    envelope = env.get_envelope("A")
    digest = task_envelope_sha256(envelope)
    services.tasks.create_task("G", "Z", "Unrelated", actor="user", objective="Not A")
    services.tasks.update_group("G", actor="user", title="Renamed group")
    assert head(services) > envelope["events_after"]                      # the log did move
    answer = env.get_envelope("A", known_hash=digest)
    assert answer == {"unchanged": True, "hash": digest, "revision": envelope["revision"]}
    fresh = env.get_envelope("A")
    assert fresh["events_after"] > envelope["events_after"]               # a full envelope still carries the new head
    assert task_envelope_sha256(fresh) == digest


def test_envelope_events_after_is_read_before_the_data(services, monkeypatch):
    env = services.envelopes
    snapshot = services.tasks._snapshot

    def snapshot_after_a_concurrent_change(conn):
        # Another writer claims A between the reads: the envelope may miss the change,
        # but then events_after must be before its event so that a reader still sees it.
        monkeypatch.setattr(services.tasks, "_snapshot", snapshot)
        services.tasks.transition("A", "claim", actor="agent:a")
        return snapshot(conn)

    monkeypatch.setattr(services.tasks, "_snapshot", snapshot_after_a_concurrent_change)
    envelope = env.get_envelope("B")
    claimed = [e for e in services.tasks.events(after=0) if e["type"] == "task.claimed"][0]
    assert envelope["events_after"] < claimed["seq"]


def test_envelope_errors(services):
    env = services.envelopes
    assert error(lambda: env.get_envelope("NOPE")).code == "not_found"
    caught = error(lambda: env.get_envelope(["A"]))
    assert (caught.code, caught.details["field"]) == ("invalid_request", "task_id")
    caught = error(lambda: env.get_envelope("A", known_hash="abc"))
    assert (caught.code, caught.details["field"]) == ("invalid_request", "known_hash")


# -------- review feedback on a retry (ORQ-T68, friction 4) --------
COMMENT = ("Rename the helper and keep the public API. " * 9)[:349] + "!"      # 350 characters, more than a constraint
CAUSE = ("Fix what the review found before the next delivery. " * 7)[:319] + "."  # 320 characters


def test_a_retry_after_a_rejection_carries_the_review_comment_and_cause_whole(services):
    env, tasks = services.envelopes, services.tasks
    start(services)
    env.submit_result("A", {"summary": "Built A."}, actor="agent:a")
    services.gates.review("A", actor="reviewer", approved=False, comment=COMMENT)
    tasks.transition("A", "request_changes", actor="user", cause=CAUSE)
    assert "review_feedback" not in env.get_envelope("A")          # still attempt 1: the next attempt gets it
    tasks.transition("A", "start", actor="agent:a")

    envelope = env.get_envelope("A")

    assert envelope["attempt"] == 2 and len(COMMENT) == 350 and len(CAUSE) == 320
    assert envelope["review_feedback"] == {"comment": COMMENT, "cause": CAUSE, "result_refs": []}
    assert tuple(envelope) == (*TASK_ENVELOPE_FIELDS, "review_feedback")
    env.submit_result("A", {"summary": "Renamed."}, actor="agent:a")
    assert env.get_envelope("A")["review_feedback"]["comment"] == COMMENT   # attempt 2 keeps what it was asked
    # Attempt 3 reads what sent attempt 2 back, not the older review.
    tasks.transition("A", "request_changes", actor="user", cause="Add the missing test.")
    tasks.transition("A", "start", actor="agent:a")
    assert env.get_envelope("A")["review_feedback"] == {"comment": "", "cause": "Add the missing test.",
                                                        "result_refs": []}


def test_a_retry_carries_the_result_of_the_reviewer_task_and_a_reviewer_reads_the_new_attempt(services):
    env, tasks = services.envelopes, services.tasks
    tasks.create_task("G", "R", "Review A", actor="user", depends_on=[{"task_id": "A", "requires": "submitted"}])
    start(services)
    env.submit_result("A", {"summary": "Built A."}, actor="agent:a")
    start(services, "R", "agent:r")
    env.submit_result("R", {"summary": "A needs a rename.", "verdict": "needs_changes"}, actor="agent:r")
    tasks.transition("A", "request_changes", actor="user")              # no comment and no cause: the result says it
    tasks.transition("A", "start", actor="agent:a")

    feedback = env.get_envelope("A")["review_feedback"]

    assert feedback == {"comment": "", "cause": "",
                        "result_refs": [{"task_id": "R", "attempt": 1, "result_ref": "result://R/1"}]}
    # The reviewer that checks the new attempt still reads it through its own dependency.
    env.submit_result("A", {"summary": "Renamed."}, actor="agent:a")
    tasks.transition("R", "request_changes", actor="user", cause="Check attempt 2 of A.")
    tasks.transition("R", "start", actor="agent:r")
    reviewer = env.get_envelope("R")
    assert reviewer["depends_on"] == [{"task_id": "A", "requires": "submitted", "status": "submitted",
                                       "result_ref": "result://A/2"}]
    assert reviewer["review_feedback"] == {"comment": "", "cause": "Check attempt 2 of A.", "result_refs": []}


def test_a_first_attempt_or_a_retry_no_review_sent_back_has_no_review_feedback(services):
    env, tasks = services.envelopes, services.tasks
    start(services)
    first = env.get_envelope("A")
    assert tuple(first) == TASK_ENVELOPE_FIELDS and b"review_feedback" not in canonical_json(first)
    env.submit_result("A", {"summary": "Built A."}, actor="agent:a")
    services.gates.review("A", actor="reviewer", approved=False, comment="Rename it.")
    assert tuple(env.get_envelope("A")) == TASK_ENVELOPE_FIELDS     # a rejection of the current attempt changes nothing
    # A second attempt that no review sent back (paused, handed on and started again) has none either.
    tasks.create_task("G", "C", "Task C", actor="user")
    start(services, "C", "agent:c")
    for action, actor in (("pause", "agent:c"), ("unclaim", "user"), ("claim", "agent:d"), ("start", "agent:d")):
        tasks.transition("C", action, actor=actor)
    retried = env.get_envelope("C")
    assert retried["attempt"] == 2 and tuple(retried) == TASK_ENVELOPE_FIELDS


# -------- blobs and artifacts --------
def test_put_blob_stores_content_once_in_a_file(services):
    env = services.envelopes
    first = env.put_blob(PATCH, actor="agent:a", media_type="text/x-patch")
    sha = hashlib.sha256(PATCH).hexdigest()
    assert first == {"ref": f"blob:sha256:{sha}", "sha256": sha, "size": len(PATCH), "media_type": "text/x-patch",
                     "created": True}
    again = env.put_blob(bytearray(PATCH), actor="agent:b", expected_sha256=f"sha256:{sha}")
    assert again["created"] is False and again["media_type"] == "text/x-patch"
    assert env.store.blob_path(sha).read_bytes() == PATCH


@pytest.mark.parametrize(("content", "kwargs", "field"), [
    ("text", {}, "content"),
    (b"x", {"media_type": "Text/Plain"}, "media_type"),
    (b"x", {"media_type": "plain"}, "media_type"),
    (b"x", {"expected_sha256": "0" * 64}, "expected_sha256"),
])
def test_put_blob_rejects_invalid_input(services, content, kwargs, field):
    caught = error(lambda: services.envelopes.put_blob(content, actor="agent:a", **kwargs))
    assert (caught.code, caught.details["field"]) == ("invalid_request", field)


def test_put_blob_size_limit_is_configurable(services):
    env = services.envelopes
    env.blob_max_bytes = 4
    assert env.put_blob(b"1234", actor="agent:a")["size"] == 4
    caught = error(lambda: env.put_blob(b"12345", actor="agent:a"))
    assert (caught.code, caught.details["field"], caught.details["limit"]) == ("invalid_request", "content", 4)


def test_get_artifact_reads_text_by_ranges(services):
    env = services.envelopes
    text = "añb€c".encode()          # 1 + 2 + 1 + 3 + 1 bytes
    ref = env.put_blob(text, actor="agent:a", media_type="text/plain")["ref"]
    whole = env.get_artifact(ref)
    assert (whole["encoding"], whole["content"], whole["length"], whole["eof"]) == ("utf-8", "añb€c", 8, True)
    cut = env.get_artifact(ref, offset=0, length=5)   # would cut the euro sign
    assert (cut["content"], cut["length"], cut["eof"]) == ("añb", 4, False)
    rest = env.get_artifact(ref, offset=cut["length"])
    assert rest["content"] == "€c" and rest["eof"] is True
    assert env.get_artifact(ref, offset=8)["content"] == ""


def test_get_artifact_reads_report_in_task_workdir(services):
    folder = services.settings.executor_workdir_root / "task-A"
    folder.mkdir(parents=True)
    report = folder / "review.md"
    report.write_bytes(b"abcdef")
    piece = services.envelopes.get_artifact("report://review.md", task_id="A", offset=2, length=3)
    assert piece["content"] == "cde"
    assert piece["length"] == 3 and piece["size"] == 6 and piece["eof"] is False
    assert piece["sha256"] == hashlib.sha256(b"abcdef").hexdigest()
    assert services.envelopes.get_artifact("report://review.md", task_id="A", offset=6)["eof"] is True
    assert services.envelopes.get_artifact("report://review.md", task_id="A", offset=6)["content"] == ""
    assert report.read_bytes() == b"abcdef"


def test_get_artifact_report_paths_and_task_isolation(services, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for folder, content in ((a, b"one"), (b, b"two")):
        (folder / "reports").mkdir(parents=True)
        (folder / "review.md").write_bytes(content)
        (folder / "reports" / "summary.txt").write_bytes(content)
    services.system.catalog.executor_routing["task_workdirs"] = {"A": str(a), "B": str(b)}
    env = services.envelopes
    assert env.get_artifact("report://review.md", task_id="A")["content"] == "one"
    assert env.get_artifact("report://review.md", task_id="B")["content"] == "two"
    assert env.get_artifact("reports/summary.txt", task_id="A")["content"] == "one"
    assert error(lambda: env.get_artifact("report://review.md", task_id="missing")).code == "not_found"
    assert error(lambda: env.get_artifact("report://review.md")).details["field"] == "task_id"


def test_get_artifact_report_uses_executor_declaration_after_task_override(services, tmp_path):
    declared, assigned = tmp_path / "declared", tmp_path / "assigned"
    for folder, value in ((declared, "declared"), (assigned, "assigned")):
        folder.mkdir()
        (folder / "review.md").write_text(value)
    services.tasks.create_task("G", "C", "Task C", actor="user", preferred="codex_cli")
    services.executors.registry.config["executors"]["codex_cli"]["workdir"] = str(declared)
    env = services.envelopes
    assert env.get_artifact("report://review.md", task_id="C")["content"] == "declared"
    services.system.catalog.executor_routing["task_workdirs"] = {"C": str(assigned)}
    assert env.get_artifact("report://review.md", task_id="C")["content"] == "assigned"


def test_get_artifact_report_prefers_the_assigned_executor_over_the_preferred_one(services, tmp_path):
    preferred, assigned = tmp_path / "preferred", tmp_path / "assigned"
    for folder in (preferred, assigned):
        folder.mkdir()
        (folder / "review.md").write_text(folder.name)
    services.tasks.create_task("G", "C", "Task C", actor="user", preferred="codex_cli")
    services.executors.registry.config["executors"]["codex_cli"]["workdir"] = str(preferred)
    services.executors.registry.config["executors"]["copilot_cli"]["workdir"] = str(assigned)
    env = services.envelopes
    assert env.get_artifact("report://review.md", task_id="C")["content"] == "preferred"
    services.tasks.transition("C", "claim", actor="executor:copilot_cli")
    assert env.get_artifact("report://review.md", task_id="C")["content"] == "assigned"


def test_get_artifact_report_missing_folder_does_not_create_it(services):
    folder = services.settings.executor_workdir_root / "task-A"
    assert not folder.exists()
    assert error(lambda: services.envelopes.get_artifact("report://review.md", task_id="A")).code == "not_found"
    assert not folder.exists()


def test_get_artifact_report_uses_platform_case_rules(services):
    folder = services.settings.executor_workdir_root / "task-A"
    folder.mkdir(parents=True)
    (folder / "Review.md").write_text("case")
    if os.name == "nt":
        assert services.envelopes.get_artifact("report://review.md", task_id="A")["content"] == "case"
    else:
        assert error(lambda: services.envelopes.get_artifact("report://review.md", task_id="A")).code == "not_found"


def test_get_artifact_report_opens_the_exact_name_beyond_the_basic_plane(services):
    folder = services.settings.executor_workdir_root / "task-A"
    folder.mkdir(parents=True)
    (folder / "a😀b.txt").write_text("exact")
    (folder / "a😀b.tx").write_text("prefix")
    assert services.envelopes.get_artifact("a😀b.txt", task_id="A")["content"] == "exact"


def test_get_artifact_report_rejects_bad_paths_and_ranges(services):
    folder = services.settings.executor_workdir_root / "task-A"
    folder.mkdir(parents=True)
    (folder / "foo..bar").write_bytes(b"literal")
    (folder / "large.txt").write_bytes(b"x" * (1024 * 1024 + 1))
    env = services.envelopes
    assert base64.b64decode(env.get_artifact("report://foo..bar", task_id="A")["content"]) == b"literal"
    for ref in ("../outside", "a/../outside", "/etc/passwd", "C:/outside", "a\\b", "report://../x"):
        assert error(lambda ref=ref: env.get_artifact(ref, task_id="A")).code == "invalid_request"
    for kwargs in ({"offset": -1}, {"offset": 8}, {"length": 0}, {"length": 1024 * 1024 + 1}):
        assert error(lambda kwargs=kwargs: env.get_artifact("report://foo..bar", task_id="A", **kwargs)).code == "invalid_request"
    assert error(lambda: env.get_artifact("report://large.txt", task_id="A", length=1)).code == "invalid_request"
    assert error(lambda: env.get_artifact("report://absent", task_id="A")).code == "not_found"


def test_get_artifact_report_rejects_more_path_forms_and_task_ids(services):
    folder = services.settings.executor_workdir_root / "task-A"
    folder.mkdir(parents=True)
    (folder / "review.md").write_text("inside")
    (folder / "edge.bin").write_bytes(b"y" * (1024 * 1024))
    env = services.envelopes
    for ref in ("review.md:stream", "C:review.md", "//server/share/x", "\\\\server\\share\\x",
                "\\\\?\\C:\\x", "./review.md", "a//review.md", "reports/.."):
        assert error(lambda ref=ref: env.get_artifact(ref, task_id="A")).code == "invalid_request"
    for ref in ("review.md.", "review.md "):
        expected = "invalid_request" if os.name == "nt" else "not_found"
        assert error(lambda ref=ref: env.get_artifact(ref, task_id="A")).code == expected
    for ref in ("NUL", "CON"):
        assert error(lambda ref=ref: env.get_artifact(ref, task_id="A")).code == "not_found"
    for task_id in (None, "", "bad id", "../A"):
        for ref in ("report://review.md", "review.md"):
            caught = error(lambda ref=ref, task_id=task_id: env.get_artifact(ref, task_id=task_id))
            assert caught.code == "invalid_request" and caught.details["field"] == "task_id"
    piece = env.get_artifact("edge.bin", task_id="A", offset=1024 * 1024 - 2, length=10)
    assert piece["length"] == 2 and piece["eof"] is True and piece["size"] == 1024 * 1024


def test_get_artifact_report_rejects_links_and_directories(services, tmp_path):
    folder = services.settings.executor_workdir_root / "task-A"
    folder.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret")
    (folder / "real.txt").write_text("inside")
    (folder / "directory").mkdir()
    env = services.envelopes
    assert error(lambda: env.get_artifact("report://directory", task_id="A")).code == "invalid_request"
    for link, target, directory, ref in ((folder / "alias.txt", folder / "real.txt", False, "alias.txt"),
                                         (folder / "linked", outside, True, "linked/secret.txt")):
        try:
            link.symlink_to(target, target_is_directory=directory)
        except (OSError, NotImplementedError):
            continue
        assert error(lambda ref=ref: env.get_artifact(ref, task_id="A")).code == "invalid_request"
    root_link = tmp_path / "root-link"
    try:
        root_link.symlink_to(folder, target_is_directory=True)
    except (OSError, NotImplementedError):
        return
    services.system.catalog.executor_routing["task_workdirs"] = {"A": str(root_link)}
    assert error(lambda: env.get_artifact("report://real.txt", task_id="A")).code == "invalid_request"


@pytest.mark.skipif(os.name != "nt", reason="Windows junctions only")
def test_get_artifact_report_rejects_junctions(services, tmp_path):
    folder = services.settings.executor_workdir_root / "task-A"
    folder.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret")
    junction = folder / "junction"
    created = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
                             capture_output=True, text=True, check=False)
    if created.returncode != 0:
        pytest.skip("Junction creation is unavailable")
    assert os.path.isjunction(junction)
    assert error(lambda: services.envelopes.get_artifact("junction/secret.txt", task_id="A")).code == "invalid_request"
    services.system.catalog.executor_routing["task_workdirs"] = {"A": str(junction)}
    assert error(lambda: services.envelopes.get_artifact("report://secret.txt", task_id="A")).code == "invalid_request"
    nested = outside / "nested"
    nested.mkdir()
    (nested / "review.txt").write_text("nested")
    services.system.catalog.executor_routing["task_workdirs"] = {"A": str(junction / "nested")}
    assert services.envelopes.get_artifact("report://review.txt", task_id="A")["content"] == "nested"


@pytest.mark.skipif(os.name == "nt", reason="POSIX symbolic links only")
def test_get_artifact_report_resolves_only_configured_ancestors(services, tmp_path):
    outside = tmp_path / "outside"
    nested = outside / "nested"
    nested.mkdir(parents=True)
    (nested / "review.txt").write_text("nested")
    ancestor = tmp_path / "ancestor"
    ancestor.symlink_to(outside, target_is_directory=True)
    services.system.catalog.executor_routing["task_workdirs"] = {"A": str(ancestor / "nested")}
    assert services.envelopes.get_artifact("report://review.txt", task_id="A")["content"] == "nested"
    assert services.envelopes.get_artifact("review.txt", task_id="A")["content"] == "nested"


@pytest.mark.parametrize("source", ["task", "declaration"])
@pytest.mark.parametrize("relative", ["relative/folder", "C:relative"] if os.name == "nt" else ["relative/folder"])
def test_get_artifact_report_rejects_relative_configured_workdir(services, source, relative):
    task_id = "A"
    if source == "task":
        services.system.catalog.executor_routing["task_workdirs"] = {"A": relative}
    else:
        task_id = "C"
        services.tasks.create_task("G", task_id, "Task C", actor="user", preferred="codex_cli")
        services.executors.registry.config["executors"]["codex_cli"]["workdir"] = relative
    caught = error(lambda: services.envelopes.get_artifact("report://review.txt", task_id=task_id))
    assert (caught.status, caught.code, caught.details["reason"]) == (409, "invalid_state", "workdir_invalid")


@pytest.mark.parametrize("configured", ["bad\x00name/task", "task\x00"])
def test_get_artifact_report_rejects_configured_workdir_with_nul(services, tmp_path, configured):
    services.system.catalog.executor_routing["task_workdirs"] = {"A": str(tmp_path / configured)}
    caught = error(lambda: services.envelopes.get_artifact("report://review.txt", task_id="A"))
    assert (caught.status, caught.code, caught.details["reason"]) == (409, "invalid_state", "workdir_invalid")


def test_get_artifact_report_rejects_ancestor_link_loop(services, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    if os.name == "nt":
        for link, target in ((first, second), (second, first)):
            created = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                                     capture_output=True, text=True, check=False)
            if created.returncode != 0:
                pytest.skip("Junction creation is unavailable")
    else:
        first.symlink_to(second, target_is_directory=True)
        second.symlink_to(first, target_is_directory=True)
    services.system.catalog.executor_routing["task_workdirs"] = {"A": str(first / "task")}
    caught = error(lambda: services.envelopes.get_artifact("report://review.txt", task_id="A"))
    assert (caught.code, caught.message) == ("invalid_request", "Report parent contains a link loop")


def test_get_artifact_report_rejects_invalid_configured_root(services, tmp_path):
    for configured, expected in ((str(tmp_path.anchor), "invalid_request"),
                                 (str(tmp_path / "missing" / "task"), "not_found"),
                                 (str(tmp_path / "parent" / ".." / "task"), "invalid_request")):
        services.system.catalog.executor_routing["task_workdirs"] = {"A": configured}
        assert error(lambda: services.envelopes.get_artifact("report://review.txt", task_id="A")).code == expected


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory handles only")
def test_get_artifact_report_rejects_posix_parent_changed_before_open(services, tmp_path, monkeypatch):
    parent = tmp_path / "parent"
    root = parent / "task"
    root.mkdir(parents=True)
    (root / "review.txt").write_text("original")
    substitute = tmp_path / "substitute"
    (substitute / "task").mkdir(parents=True)
    (substitute / "task" / "review.txt").write_text("substitute")
    services.system.catalog.executor_routing["task_workdirs"] = {"A": str(root)}
    original_open = os.open
    swapped = False

    def swap_then_open(path, flags, *args, **kwargs):
        nonlocal swapped
        if path == parent and not swapped:
            swapped = True
            parent.rename(tmp_path / "kept")
            substitute.rename(parent)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_then_open)
    assert error(lambda: services.envelopes.get_artifact("report://review.txt", task_id="A")).code == "invalid_request"
    assert swapped


@pytest.mark.skipif(os.name != "nt", reason="Windows directory handles only")
def test_get_artifact_report_rejects_windows_parent_volume_mismatch(services, tmp_path, monkeypatch):
    parent = tmp_path / "parent"
    root = parent / "task"
    root.mkdir(parents=True)
    (root / "review.txt").write_text("inside")
    services.system.catalog.executor_routing["task_workdirs"] = {"A": str(root)}
    resolved_parent = parent.resolve(strict=True)
    real_stat = os.stat
    patched_calls = 0

    def changed_volume(path, *args, **kwargs):
        nonlocal patched_calls
        result = real_stat(path, *args, **kwargs)
        if os.fspath(path) == os.fspath(resolved_parent):
            patched_calls += 1
            values = list(result)
            values[2] = result.st_dev ^ 1
            return os.stat_result(values)
        return result

    monkeypatch.setattr(os, "stat", changed_volume)
    assert error(lambda: services.envelopes.get_artifact("report://review.txt", task_id="A")).code == "invalid_request"
    assert patched_calls > 0


@pytest.mark.skipif(os.name != "nt", reason="Windows directory handles only")
def test_windows_handle_identity_matches_stat(tmp_path):
    from ctypes import wintypes

    directory = tmp_path / "directory"
    directory.mkdir()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateFileW(str(directory), 0x80 | 0x20, 7, None, 3, 0x02000000, None)
    assert handle != ctypes.c_void_p(-1).value
    try:
        info = os.stat(directory)
        assert envelope_module._windows_handle_identity(handle) == (info.st_dev, info.st_ino)
    finally:
        assert kernel.CloseHandle(handle)


@pytest.mark.skipif(os.name != "nt", reason="Windows directory handles only")
def test_get_artifact_report_rejects_windows_parent_changed_before_open(services, tmp_path, monkeypatch):
    parent = tmp_path / "parent"
    root = parent / "task"
    root.mkdir(parents=True)
    (root / "review.txt").write_text("original")
    substitute = tmp_path / "substitute"
    (substitute / "task").mkdir(parents=True)
    (substitute / "task" / "review.txt").write_text("substitute")
    services.system.catalog.executor_routing["task_workdirs"] = {"A": str(root)}
    real_dll = ctypes.WinDLL
    real_kernel = real_dll("kernel32", use_last_error=True)
    real_open = real_kernel.CreateFileW
    swapped = False

    class ParentOpen:
        def __setattr__(self, name, value):
            setattr(real_open, name, value)

        def __call__(self, *args):
            nonlocal swapped
            if args[0] == str(parent) and not swapped:
                swapped = True
                parent.rename(tmp_path / "kept")
                substitute.rename(parent)
            return real_open(*args)

    class KernelDll:
        CreateFileW = ParentOpen()

        def __getattr__(self, name):
            return getattr(real_kernel, name)

    monkeypatch.setattr(ctypes, "WinDLL", lambda name, *args, **kwargs:
                        KernelDll() if name == "kernel32" else real_dll(name, *args, **kwargs))
    assert error(lambda: services.envelopes.get_artifact("report://review.txt", task_id="A")).code == "invalid_request"
    assert swapped


@pytest.mark.skipif(os.name != "nt", reason="Windows native handle race only")
def test_get_artifact_report_parent_swap_uses_open_handle(services, tmp_path, monkeypatch):
    folder = services.settings.executor_workdir_root / "task-A"
    reports = folder / "reports"
    reports.mkdir(parents=True)
    (reports / "review.txt").write_text("inside")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "review.txt").write_text("outside")
    real_dll = ctypes.WinDLL
    real_open = real_dll("ntdll").NtCreateFile
    swapped = False

    class NativeOpen:
        def __setattr__(self, name, value):
            setattr(real_open, name, value)

        def __call__(self, *args):
            nonlocal swapped
            if args[8] & 0x40 and not swapped:  # FILE_NON_DIRECTORY_FILE: final component
                swapped = True
                reports.rename(folder / "kept")
                created = subprocess.run(["cmd", "/c", "mklink", "/J", str(reports), str(outside)],
                                         capture_output=True, text=True, check=False)
                if created.returncode != 0:
                    pytest.skip("Junction creation is unavailable")
            return real_open(*args)

    class NativeDll:
        NtCreateFile = NativeOpen()

    monkeypatch.setattr(ctypes, "WinDLL", lambda name, *args, **kwargs:
                        NativeDll() if name == "ntdll" else real_dll(name, *args, **kwargs))
    assert services.envelopes.get_artifact("reports/review.txt", task_id="A")["content"] == "inside"
    assert swapped


@pytest.mark.skipif(os.name == "nt", reason="POSIX special files only")
def test_get_artifact_report_rejects_special_file(services):
    folder = services.settings.executor_workdir_root / "task-A"
    folder.mkdir(parents=True)
    os.mkfifo(folder / "pipe")
    assert error(lambda: services.envelopes.get_artifact("report://pipe", task_id="A")).code == "invalid_request"


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory handles only")
def test_get_artifact_report_parent_swap_keeps_open_directory(services, tmp_path, monkeypatch):
    folder = services.settings.executor_workdir_root / "task-A"
    reports = folder / "reports"
    reports.mkdir(parents=True)
    (reports / "review.txt").write_text("inside")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "review.txt").write_text("outside")
    original_open = os.open
    swapped = False

    def swap_then_open(path, flags, *args, **kwargs):
        nonlocal swapped
        if path == "review.txt" and not swapped:
            swapped = True
            reports.rename(folder / "kept")
            reports.symlink_to(outside, target_is_directory=True)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_then_open)
    assert services.envelopes.get_artifact("reports/review.txt", task_id="A")["content"] == "inside"
    assert swapped


def test_get_artifact_returns_binary_and_non_utf8_text_as_base64(services):
    env = services.envelopes
    data = bytes(range(256))
    ref = env.put_blob(data, actor="agent:a")["ref"]
    part = env.get_artifact(ref, offset=10, length=20)
    assert part["encoding"] == "base64" and base64.b64decode(part["content"]) == data[10:30]
    latin = env.put_blob("ñ".encode("latin-1"), actor="agent:a", media_type="text/plain")["ref"]
    assert env.get_artifact(latin)["encoding"] == "base64"


def test_get_artifact_errors(services):
    env = services.envelopes
    ref = env.put_blob(b"abc", actor="agent:a")["ref"]
    cases = [
        (lambda: env.get_artifact("doc://README.md"), "invalid_request"),
        (lambda: env.get_artifact("result://A/1"), "invalid_request"),
        (lambda: env.get_artifact("not a ref"), "invalid_request"),
        (lambda: env.get_artifact(ref, offset=4), "invalid_request"),
        (lambda: env.get_artifact(ref, length=0), "invalid_request"),
        (lambda: env.get_artifact(ref, length=1024 * 1024 + 1), "invalid_request"),
        (lambda: env.get_artifact("blob:sha256:" + "0" * 64), "not_found"),
    ]
    for call, code in cases:
        assert error(call).code == code


# -------- results --------
def test_submit_result_stores_it_and_submits_the_task_in_one_step(services):
    env = services.envelopes
    start(services)
    result = patch_result(services)
    seq = head(services)
    answer = env.submit_result("A", result, actor="agent:a")
    assert answer["duplicate"] is False and answer["task"]["state"] == "submitted"
    stored = answer["result"]
    assert (stored["ref"], stored["task_id"], stored["attempt"], stored["agent"]) == ("result://A/1", "A", 1, "agent:a")
    assert stored["summary"] == "Built A." and stored["decisions"] == []
    events = services.tasks.events(after=seq)
    assert [event["type"] for event in events] == ["task.submitted", "result.submitted"]
    submitted = events[-1]
    assert submitted["type"] == "result.submitted" and submitted["ref"] == "result://A/1"
    assert submitted["payload"] == {"attempt": 1, "result_ref": "result://A/1", "files_count": 1,
                                    "patch_blob": f"blob:{result['patch']['blob']}", "patch_size": len(PATCH)}
    assert "Built A." not in str(submitted["payload"])     # the event does not carry the summary


def test_submit_result_is_idempotent_and_rejects_other_content(services):
    env = services.envelopes
    start(services)
    result = patch_result(services)
    first = env.submit_result("A", result, actor="agent:a")
    seq = head(services)
    replay = env.submit_result("A", dict(result), actor="agent:a")
    assert replay["duplicate"] is True and replay["result"] == first["result"]
    assert head(services) == seq                          # nothing written
    caught = error(lambda: env.submit_result("A", {**result, "summary": "Other."}, actor="agent:a"))
    assert caught.code == "invalid_state" and caught.details["ref"] == "result://A/1"
    assert error(lambda: env.submit_result("A", {"summary": "No patch."}, actor="agent:a")).code == "invalid_state"
    assert len(env.list_results("A")) == 1


def test_old_and_new_results_round_trip_without_store_migration(services):
    env, tasks = services.envelopes, services.tasks
    start(services)
    old = env.submit_result("A", {"summary": "First try."}, actor="agent:a")["result"]
    assert {key for key in old if key in TASK_RESULT_FIELDS} == set(TASK_RESULT_FIELDS)
    assert not any(key in old for key in ("verdict", "risks", "usage", "paths"))
    assert env.submit_result("A", {"summary": "First try."}, actor="agent:a")["duplicate"] is True
    tasks.transition("A", "request_changes", actor="user")
    tasks.transition("A", "start", actor="agent:a")
    new_data = {"summary": "Second try.", "verdict": "ready", "risks": ["Needs review"],
                "usage": {"tokens": 100, "seconds": 2.5},
                "paths": ["report://run_1", "reports/summary.txt"]}
    new = env.submit_result("A", new_data, actor="agent:a")["result"]
    for field in ("verdict", "risks", "usage", "paths"):
        assert new[field] == new_data[field]
        assert env.get_result("A")[field] == new_data[field]
    assert env.get_result("A", attempt=1)["result_sha256"] == old["result_sha256"]
    assert not any(key in env.get_result("A", attempt=1) for key in ("verdict", "risks", "usage", "paths"))
    assert new["result_sha256"] != old["result_sha256"]


def test_submit_result_follows_the_submit_rules_and_writes_nothing_when_refused(services):
    env = services.envelopes
    result = {"summary": "Analysis only."}
    assert error(lambda: env.submit_result("NOPE", result, actor="agent:a")).code == "not_found"
    assert error(lambda: env.submit_result("A", result, actor="agent:a")).code == "invalid_state"   # never started
    start(services)
    caught = error(lambda: env.submit_result("A", result, actor="agent:z"))
    assert caught.code == "invalid_state" and caught.details["assignee"] == "agent:a"
    services.tasks.transition("A", "pause", actor="agent:a")
    assert error(lambda: env.submit_result("A", result, actor="agent:a")).code == "invalid_state"
    assert env.list_results("A") == [] and services.tasks.get_task("A")["state"] == "paused"


@pytest.mark.parametrize(("result", "field"), [
    ({"summary": ""}, "summary"),
    ({"summary": "x", "attempt": 2}, "attempt"),
    ({"summary": "x", "agent": "agent:b"}, "agent"),
    ({"summary": "x", "patch": {"blob": "sha256:" + "0" * 64, "files": ["src/a.py"]}}, "patch.blob"),
    ({"summary": "x", "patch": {"blob": "sha256:abc", "files": []}}, "patch.blob"),
    ({"summary": "x", "requests": [{"to": "user"}]}, "requests.what"),
])
def test_submit_result_validates_the_result(services, result, field):
    start(services)
    caught = error(lambda: services.envelopes.submit_result("A", result, actor="agent:a"))
    assert (caught.code, caught.details["field"]) == ("invalid_request", field)
    assert services.tasks.get_task("A")["state"] == "running"


def test_submit_result_rejects_oversized_usage_integer(services):
    start(services)
    caught = error(lambda: services.envelopes.submit_result(
        "A", {"summary": "Done.", "usage": {"huge": 10**4301}}, actor="agent:a"))
    assert (caught.code, caught.status, caught.details["field"]) == ("invalid_request", 422, "usage.huge")
    assert services.tasks.get_task("A")["state"] == "running"


def test_a_new_attempt_takes_a_new_result_and_plain_submit_still_works(services):
    env, tasks = services.envelopes, services.tasks
    start(services)
    env.submit_result("A", {"summary": "First try."}, actor="agent:a")
    tasks.transition("A", "request_changes", actor="user")
    tasks.transition("A", "start", actor="agent:a")
    env.submit_result("A", {"summary": "Second try."}, actor="agent:a")
    assert [item["ref"] for item in env.list_results("A")] == ["result://A/2", "result://A/1"]
    assert env.get_result("A")["summary"] == "Second try."
    assert env.get_result("A", attempt=1)["summary"] == "First try."
    assert env.get_result("result://A/1")["summary"] == "First try."
    tasks.create_task("G", "C", "Task C", actor="user")
    start(services, "C", "agent:c")
    assert tasks.transition("C", "submit", actor="agent:c")["state"] == "submitted"   # no result needed


def test_result_reads(services):
    env = services.envelopes
    start(services)
    result = patch_result(services)
    env.submit_result("A", result, actor="agent:a")
    full = env.get_result("result://A/1")
    assert full["patch"] == result["patch"] and len(full["result_sha256"]) == 64
    summary = env.list_results("A")[0]
    assert summary == {"ref": "result://A/1", "task_id": "A", "attempt": 1, "agent": "agent:a",
                       "summary": "Built A.", "patch_blob": f"blob:{result['patch']['blob']}", "files_count": 1,
                       "result_sha256": full["result_sha256"], "created_at": full["created_at"]}
    assert env.list_results("B") == []
    for call, code in [
        (lambda: env.get_result("B"), "not_found"),
        (lambda: env.get_result("result://A/2"), "not_found"),
        (lambda: env.get_result("NOPE"), "not_found"),
        (lambda: env.list_results("NOPE"), "not_found"),
        (lambda: env.get_result("doc://README.md"), "invalid_request"),
        (lambda: env.get_result("result://A/1", attempt=1), "invalid_request"),
        (lambda: env.get_result("A", attempt=0), "invalid_request"),
    ]:
        assert error(call).code == code


# -------- cursors --------
def test_cursor_reads_do_not_move_it_and_ack_does_never_backwards(services):
    env = services.envelopes
    top = head(services)
    assert env.get_cursor("agent:x") == {"consumer": "agent:x", "scope": "", "seq": 0, "head": top}
    first = env.read_events("agent:x", limit=2)
    assert [e["type"] for e in first["events"]] == ["group.created", "task.created"]
    assert (first["cursor"], first["head"], first["has_more"]) == (0, top, True)
    assert env.read_events("agent:x", limit=2) == first        # reading again: same events
    assert env.ack_events("agent:x", first["events"][-1]["seq"])["seq"] == 2
    rest = env.read_events("agent:x")
    assert rest["cursor"] == 2 and rest["has_more"] is False
    assert [e["seq"] for e in rest["events"]] == list(range(3, top + 1))
    assert env.ack_events("agent:x", 1)["seq"] == 2            # never backwards
    caught = error(lambda: env.ack_events("agent:x", top + 1))
    assert (caught.code, caught.details["field"]) == ("invalid_request", "seq")


def test_cursors_are_per_consumer_and_scope(services):
    env = services.envelopes
    services.tasks.create_group("H", "Other", actor="user")
    env.ack_events("agent:x", head(services))
    assert env.get_cursor("agent:y")["seq"] == 0
    assert env.get_cursor("agent:x", scope="group:G")["seq"] == 0
    in_group = env.read_events("agent:x", scope="group:G")["events"]
    assert in_group and all(e["group_id"] == "G" for e in in_group)
    in_task = env.read_events("agent:x", scope="task:B")["events"]
    assert in_task and all(e["task_id"] == "B" for e in in_task)


def test_read_events_filters_by_type_and_by_assignee(services):
    env = services.envelopes
    start(services)
    env.submit_result("A", {"summary": "Done."}, actor="agent:a")
    only = env.read_events("agent:x", types=["result.submitted"], limit=1)
    assert [e["type"] for e in only["events"]] == ["result.submitted"] and only["has_more"] is False
    mine = env.read_events("agent:a", assigned_to_me=True)["events"]
    assert mine and {e["task_id"] for e in mine} == {"A"}
    assert env.read_events("agent:nobody", assigned_to_me=True)["events"] == []


@pytest.mark.parametrize(("call", "field"), [
    (lambda env: env.get_cursor(""), "consumer"),
    (lambda env: env.get_cursor("x" * 101), "consumer"),
    (lambda env: env.get_cursor("agent:x", scope="team"), "scope"),
    (lambda env: env.get_cursor("agent:x", scope="task:bad id"), "scope"),
    (lambda env: env.read_events("agent:x", limit=0), "limit"),
    (lambda env: env.read_events("agent:x", limit=1001), "limit"),
    (lambda env: env.read_events("agent:x", types="task.created"), "types"),
    (lambda env: env.read_events("agent:x", types=3), "types"),
    (lambda env: env.read_events("agent:x", assigned_to_me="yes"), "assigned_to_me"),
    (lambda env: env.ack_events("agent:x", -1), "seq"),
    (lambda env: env.ack_events("agent:x", True), "seq"),
])
def test_cursor_errors(services, call, field):
    caught = error(lambda: call(services.envelopes))
    assert (caught.code, caught.details["field"]) == ("invalid_request", field)
