# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T71a: asking another model to review a task creates the reviewer task with its context, and launches nothing.

One reviewer per attempt of the author, in the author's group: read-only, depending on the author with
``requires="submitted"`` and holding the author's ``result://`` in its context. The author's own text goes only to the
constraints, cut to the envelope limits. The service, ``POST /api/v1/tasks/{task_id}/review-request`` and
``multiagent task review-request`` answer the same JSON."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from multiagent import cli
from multiagent.api import create_app
from multiagent.services import ServiceError
from multiagent.services import review_requests as module
from multiagent.services.review_requests import ReviewRequestServices
from multiagent.tasks.envelopes import MAX_CONSTRAINT_CHARS, MAX_CONSTRAINTS, parse_reference, validate_reference
from tests.test_cli_parity import _ClientContext
from tests.test_envelope_services import PATCH, make_services

ROOT = Path(__file__).resolve().parents[1]
FOLDER = "fld-0123456789ab"
OBJECTIVE = ('Review the result of the task "Build the page". Read the referenced result and the files it lists. '
             "Reply with a verdict (approve or request changes), the risks you found, and what should change. "
             "Do not modify any file.")
FIRST = {"review_task_id": "A-review-1", "author_task_id": "A", "author_attempt": 1}


@pytest.fixture
def services(tmp_path: Path):
    services = make_services(tmp_path / "local")
    services.tasks.create_group("G", "Group", actor="user", authorized=True)
    services.tasks.create_task("G", "A", "Build the page", actor="user", objective="Build the landing page.",
                               file_scope=["site/index.html"])
    yield services
    services.runs.close()


def error(call) -> ServiceError:
    with pytest.raises(ServiceError) as caught:
        call()
    return caught.value


def head(services) -> int:
    return services.envelopes.get_cursor("probe")["head"]


def task_ids(services) -> list[str]:
    return [task["id"] for task in services.tasks.list_tasks()]


def submit(services, task_id: str = "A", *, agent: str = "agent:a", summary: str = "Built the page.",
           files: list[str] | None = None, **fields) -> dict:
    """Run the author to ``submitted`` with a result of its current attempt (claim only when it is ready)."""
    if services.tasks.get_task(task_id)["status"] == "ready":
        services.tasks.transition(task_id, "claim", actor=agent)
    services.tasks.transition(task_id, "start", actor=agent)
    blob = services.envelopes.put_blob(PATCH, actor=agent, media_type="text/x-patch")
    result = {"summary": summary, "patch": {"blob": f"sha256:{blob['sha256']}",
                                            "files": files if files is not None else ["site/index.html"]}, **fields}
    return services.envelopes.submit_result(task_id, result, actor=agent)


def invoke_cli(monkeypatch, capsys, client: TestClient, args: list[str]) -> dict:
    monkeypatch.setattr(cli, "api_client", lambda: _ClientContext(client))
    cli.main(args)
    return json.loads(capsys.readouterr().out)


# --- the service --------------------------------------------------------------------------------------------------

def test_the_service_is_registered_in_the_facade(services):
    assert isinstance(services.review_requests, ReviewRequestServices)


def test_a_submitted_author_with_a_result_gets_one_read_only_reviewer_in_its_group(services):
    submit(services)
    before = task_ids(services)
    answer = services.review_requests.request_review("A", actor="user:ana")
    assert answer == {**FIRST, "created": True}
    assert task_ids(services) == [*before, "A-review-1"]
    review = services.tasks.get_task("A-review-1")
    assert (review["group_id"], review["title"], review["objective"]) == ("G", "Review: Build the page", OBJECTIVE)
    assert review["depends_on"] == [{"task_id": "A", "requires": "submitted", "satisfied": True}]
    assert review["file_scope"] == []
    assert (review["state"], review["status"], review["assignee"], review["created_by"]) == (
        "open", "ready", "", "user:ana")
    assert "continuity" not in review
    refs = services.envelopes.store.task_context("A-review-1")["context_refs"]
    assert refs == ["result://A/1"]
    # The reference follows the grammar of services/envelopes.py: it is a result that the core resolves.
    assert validate_reference(refs[0], field="context_refs") == refs[0]
    parsed = parse_reference(refs[0], field="context_refs")
    assert (parsed.scheme, parsed.task_id, parsed.attempt) == ("result", "A", 1)
    assert services.envelopes.get_result(refs[0])["summary"] == "Built the page."


def test_the_author_text_goes_only_to_the_constraints(services):
    submit(services, summary="Built the page\nwith the hero block.", verdict="ready",
           files=["site/index.html", "site/app.css"], paths=["site/app.css", "site/notes.txt", "report://checks"])
    services.review_requests.request_review("A", actor="user")
    envelope = services.envelopes.get_envelope("A-review-1")
    assert envelope["objective"] == OBJECTIVE
    assert "hero" not in envelope["objective"]
    assert envelope["constraints"] == [
        "Author summary: Built the page with the hero block.", "Author verdict: ready",
        "Author changed: site/index.html", "Author changed: site/app.css", "Author changed: site/notes.txt"]


def test_the_reviewer_envelope_carries_the_author_result_in_its_dependency(services):
    submit(services)
    services.review_requests.request_review("A", actor="user")
    envelope = services.envelopes.get_envelope("A-review-1")
    assert envelope["depends_on"] == [{"task_id": "A", "requires": "submitted", "status": "submitted",
                                       "result_ref": "result://A/1"}]
    assert envelope["artifact_refs"] == [f"blob:sha256:{hashlib.sha256(PATCH).hexdigest()}"]
    assert (envelope["context_refs"], envelope["file_scope"], envelope["status"]) == (["result://A/1"], [], "ready")
    assert "review_feedback" not in envelope


def test_asking_twice_for_the_same_attempt_returns_the_same_reviewer_unchanged(services):
    submit(services)
    first = services.review_requests.request_review("A", actor="user")
    review = services.tasks.get_task("A-review-1")
    seq = head(services)
    second = services.review_requests.request_review("A", actor="agent:other")
    assert second == {**first, "created": False}
    assert head(services) == seq
    assert services.tasks.get_task("A-review-1") == review
    assert [task_id for task_id in task_ids(services) if "review" in task_id] == ["A-review-1"]


def test_a_new_attempt_after_changes_gets_its_own_reviewer_with_the_new_result(services):
    submit(services, summary="First try.")
    services.review_requests.request_review("A", actor="user")
    services.tasks.transition("A", "request_changes", actor="user", cause="The hero block is missing.")
    submit(services, summary="Second try.")
    answer = services.review_requests.request_review("A", actor="user")
    assert answer == {"review_task_id": "A-review-2", "author_task_id": "A", "author_attempt": 2, "created": True}
    assert services.envelopes.store.task_context("A-review-2")["context_refs"] == ["result://A/2"]
    assert services.envelopes.store.task_context("A-review-1")["context_refs"] == ["result://A/1"]
    assert services.envelopes.get_envelope("A-review-2")["constraints"][0] == "Author summary: Second try."
    assert services.tasks.get_task("A-review-2")["depends_on"] == [
        {"task_id": "A", "requires": "submitted", "satisfied": True}]


@pytest.mark.parametrize("state", ["open", "running", "accepted", "failed"])
def test_an_author_that_is_not_submitted_gets_no_reviewer(services, state):
    if state == "running":
        for action in ("claim", "start"):
            services.tasks.transition("A", action, actor="agent:a")
    elif state == "accepted":
        submit(services)
        services.tasks.transition("A", "accept", actor="user")
    elif state == "failed":
        for action in ("claim", "start", "fail"):
            services.tasks.transition("A", action, actor="agent:a")
    assert services.tasks.get_task("A")["state"] == state
    seq, before = head(services), task_ids(services)
    caught = error(lambda: services.review_requests.request_review("A", actor="user"))
    assert (caught.code, caught.status, caught.details["reason"]) == ("invalid_state", 409, "author_not_submitted")
    assert (head(services), task_ids(services)) == (seq, before)


def test_a_submitted_author_without_a_result_gets_no_reviewer(services):
    for action in ("claim", "start", "submit"):
        services.tasks.transition("A", action, actor="agent:a")
    seq, before = head(services), task_ids(services)
    caught = error(lambda: services.review_requests.request_review("A", actor="user"))
    assert (caught.code, caught.details["reason"]) == ("invalid_state", "no_result")
    assert (head(services), task_ids(services)) == (seq, before)


def test_a_closed_group_is_not_reopened(services):
    services.tasks.create_group("C", "Closed group", actor="user", authorized=True)
    services.tasks.create_task("C", "C1", "Write the copy", actor="user")
    for action in ("claim", "start"):
        services.tasks.transition("C1", action, actor="agent:a")
    services.envelopes.submit_result("C1", {"summary": "Wrote the copy."}, actor="agent:a")
    services.tasks.record_delivery_fact("C1", delivery_ref="result://C1/1",
                                        delivery_sha256=hashlib.sha256(b"copy").hexdigest(), has_patch=False,
                                        patchset_sha256="", actor="user")
    group = services.tasks.get_group("C")
    closed = services.tasks.set_group_state("C", "closed", actor="user", cause="Done",
                                            expected_revision=group["revision"])
    seq, before = head(services), task_ids(services)
    caught = error(lambda: services.review_requests.request_review("C1", actor="user"))
    assert (caught.code, caught.details["reason"]) == ("invalid_state", "group_closed")
    assert services.tasks.get_group("C") == closed
    assert (head(services), task_ids(services)) == (seq, before)


def test_unknown_task_and_bad_actor(services):
    submit(services)
    assert error(lambda: services.review_requests.request_review("NOPE", actor="user")).code == "not_found"
    caught = error(lambda: services.review_requests.request_review("A", actor=" "))
    assert (caught.code, caught.details["field"]) == ("invalid_request", "actor")
    assert "A-review-1" not in task_ids(services)


def test_a_task_that_already_has_the_reviewer_id_but_is_not_a_reviewer_is_left_alone(services):
    services.tasks.create_task("G", "A-review-1", "Something else", actor="user")
    submit(services)
    taken = services.tasks.get_task("A-review-1")
    seq = head(services)
    caught = error(lambda: services.review_requests.request_review("A", actor="user"))
    assert (caught.code, caught.details["reason"]) == ("invalid_state", "review_id_taken")
    assert head(services) == seq and services.tasks.get_task("A-review-1") == taken


def test_the_reviewer_reads_the_same_registered_folder_as_the_author(services):
    services.tasks._edit_continuity("A", {"folder_id": FOLDER}, actor="user")
    submit(services)
    services.review_requests.request_review("A", actor="user")
    assert services.tasks.get_task("A-review-1")["continuity"] == {"folder_id": FOLDER}


def test_in_a_group_without_authorization_the_reviewer_waits_like_any_other_task(services):
    submit(services)
    services.tasks.update_group("G", actor="user", authorized=False)
    pending = services.user_approvals.pending()
    services.review_requests.request_review("A", actor="user")
    assert services.tasks.get_group("G")["authorized"] is False
    assert services.user_approvals.pending() == pending
    assert "A-review-1" not in [task["id"] for task in services.tasks.ready_tasks()]
    caught = error(lambda: services.tasks.transition("A-review-1", "claim", actor="agent:reviewer"))
    assert caught.details["reason"] == "group_not_authorized"


def test_an_authorization_asked_before_the_reviewer_existed_no_longer_applies(services):
    submit(services)
    services.tasks.update_group("G", actor="user", authorized=False)
    asked = services.tasks.request_group_authorization("G", actor="agent:planner")
    services.review_requests.request_review("A", actor="user")
    services.user_approvals.decide(asked["approval_id"], "approve")
    caught = error(lambda: services.tasks.authorize_group_with_approval("G", asked["approval_id"]))
    assert (caught.code, caught.details["reason"]) == ("invalid_state", "group_changed")
    assert services.tasks.get_group("G")["authorized"] is False


def test_asking_for_a_review_launches_nothing(services, monkeypatch):
    submit(services)

    def refuse(*args, **kwargs):
        raise AssertionError("asking for a review must not launch anything")

    monkeypatch.setattr(services.executors, "run_task", refuse)
    seq = head(services)
    services.review_requests.request_review("A", actor="user")
    assert [event["type"] for event in services.tasks.events(after=seq)] == [
        "task.created", "dependency.added", "task.context_updated"]
    assert services.tasks.get_task("A-review-1")["state"] == "open"


# --- ids and constraints -------------------------------------------------------------------------------------------

def test_the_reviewer_id_is_short_enough_for_any_author_id():
    assert module.review_task_id("A", 3) == "A-review-3"
    fits = "a" * 119
    assert module.review_task_id(fits, 1) == f"{fits}-review-1" and len(f"{fits}-review-1") == 128
    longer = "a" * 120
    digest = hashlib.sha256(longer.encode("utf-8")).hexdigest()[:16]
    assert module.review_task_id(longer, 12) == f"review-{digest}-12"


def test_a_long_author_id_gets_a_short_reviewer_id_and_stays_idempotent(services):
    long_id = "L" + "o" * 119 + "ng"
    services.tasks.create_task("G", long_id, "Long", actor="user")
    submit(services, long_id, files=["site/long.html"])
    answer = services.review_requests.request_review(long_id, actor="user")
    digest = hashlib.sha256(long_id.encode("utf-8")).hexdigest()[:16]
    assert answer == {"review_task_id": f"review-{digest}-1", "author_task_id": long_id, "author_attempt": 1,
                      "created": True}
    assert services.review_requests.request_review(long_id, actor="user")["created"] is False
    assert services.envelopes.store.task_context(answer["review_task_id"])["context_refs"] == [f"result://{long_id}/1"]


def test_the_constraints_stay_within_the_envelope_limits_for_a_long_summary_and_many_files():
    result = {"summary": "word " * 800, "verdict": "needs_changes",
              "patch": {"blob": "sha256:" + "a" * 64, "files": [f"src/module_{i:02}.py" for i in range(50)]}}
    items = module.review_constraints(result)
    assert len(items) == MAX_CONSTRAINTS
    assert all(0 < len(item) <= MAX_CONSTRAINT_CHARS and item == item.strip() for item in items)
    assert items[0].startswith("Author summary: word word") and items[0].endswith("…")
    assert items[1] == "Author verdict: needs_changes"
    assert items[2:] == [f"Author changed: src/module_{i:02}.py" for i in range(18)]


def test_a_path_too_long_for_a_constraint_keeps_its_end():
    path = "docs/" + "d" * 290 + ".md"
    [item] = module.review_constraints({"summary": "", "paths": [path]})
    assert len(item) == MAX_CONSTRAINT_CHARS
    assert item.startswith("Author changed: …") and item.endswith("d.md")


def test_an_author_with_fifty_files_and_the_longest_summary_gets_twenty_short_constraints(services):
    submit(services, summary="x" * 1500, files=[f"site/page_{i:02}.html" for i in range(50)])
    services.review_requests.request_review("A", actor="user")
    constraints = services.envelopes.get_envelope("A-review-1")["constraints"]
    assert len(constraints) == MAX_CONSTRAINTS and max(map(len, constraints)) <= MAX_CONSTRAINT_CHARS
    assert constraints[-1] == "Author changed: site/page_18.html"


# --- the API and the CLI -------------------------------------------------------------------------------------------

def test_the_cli_and_the_api_answer_the_same_json_as_the_service(services, monkeypatch, capsys):
    submit(services)
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        response = client.post("/api/v1/tasks/A/review-request", json={"actor": "user:ana"})
        assert (response.status_code, response.json()) == (200, {**FIRST, "created": True})
        again = services.review_requests.request_review("A", actor="user")
        assert again == {**FIRST, "created": False}
        assert client.post("/api/v1/tasks/A/review-request", json={"actor": "user"}).json() == again
        assert invoke_cli(monkeypatch, capsys, client, ["task", "review-request", "A", "--actor", "user"]) == again
    assert services.tasks.get_task("A-review-1")["created_by"] == "user:ana"


def test_the_cli_without_actor_asks_as_user(services, monkeypatch, capsys):
    submit(services)
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        assert invoke_cli(monkeypatch, capsys, client, ["task", "review-request", "A"]) == {**FIRST, "created": True}
    assert services.tasks.get_task("A-review-1")["created_by"] == "user"


def test_the_api_route_keeps_the_guard_of_its_neighbours_and_the_shared_errors(services):
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        refused = client.post("/api/v1/tasks/A/review-request", json={"actor": "user"})
        assert refused.status_code == 409
        assert (refused.json()["detail"]["code"], refused.json()["detail"]["details"]["reason"]) == (
            "invalid_state", "author_not_submitted")
        assert client.post("/api/v1/tasks/NOPE/review-request", json={"actor": "user"}).status_code == 404
        submit(services)
        assert client.post("/api/v1/tasks/A/review-request", json={}).status_code == 422
        assert client.post("/api/v1/tasks/A/review-request",
                           json={"actor": "user", "authorized": True}).status_code == 422
        cross_site = client.post("/api/v1/tasks/A/review-request", json={"actor": "user"},
                                 headers={"Origin": "http://elsewhere.example"})
        assert cross_site.status_code == 403
        assert "A-review-1" not in task_ids(services)


def test_the_docs_name_the_route_and_the_command():
    tasks = (ROOT / "docs" / "TASKS.md").read_text(encoding="utf-8")
    api = (ROOT / "docs" / "API.md").read_text(encoding="utf-8")
    assert "### Asking another model to review" in tasks and "task review-request" in tasks
    assert "/api/v1/tasks/{task_id}/review-request" in api
