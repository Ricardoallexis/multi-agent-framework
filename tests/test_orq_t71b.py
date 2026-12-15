# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T71b: the chat of an app asks another app to review its result, and the person decides, from the GUI server.

The routes are ``POST /gui/api/executors/launch/{task_id}/review`` (create the reviewer with ORQ-T71a's service and launch
it, read only, with ``run_task``) and ``POST /gui/api/executors/launch/{task_id}/review/decision`` (accept, or ask for
changes with the reviewer's result as feedback). Both need the GUI token; the actor is always ``user:operator``. The apps
are the fakes of ``test_gui_executor_launch``: no real CLI is started and no quota is spent."""
from __future__ import annotations

import pytest

from multiagent.services.review_requests import review_task_id
from test_executor_recipe_launch import RID, activate, launch as recipe_launch, store_recipe
from test_executor_recipe_service import HELP_STDIN, Fake, stdin_recipe
from test_executor_recipe_launch import world as recipe_world            # noqa: F401  (a fixture)
from test_gui_executor_launch import GUI_LAUNCH, GuiWorld, launch_body, post_launch

AUTHOR_MODEL = "gpt-6.1-sol"
REVIEW_MODEL = "gpt-6-luna"


@pytest.fixture
def world(tmp_path, monkeypatch):
    instance = GuiWorld(tmp_path, monkeypatch)
    instance.configure({"codex_cli", "copilot_cli", "claude_cli"})
    yield instance
    instance.client.close()
    instance.services.runs.close()


def make_author(world, executor_id="codex_cli", model=AUTHOR_MODEL) -> str:
    response = post_launch(world, launch_body(executor_id, model=model))
    assert response.status_code == 200, response.text
    task_id = response.json()["task_id"]
    assert world.services.tasks.get_task(task_id)["state"] == "submitted"
    return task_id


def review_body(executor_id="copilot_cli", model=REVIEW_MODEL, **values):
    body = {"executor_id": executor_id, "confirmed": True, **values}
    if model is not None:
        body["model"] = model
    return body


def ask(world, author, **values):
    return post_launch(world, review_body(**values), f"{GUI_LAUNCH}/{author}/review")


def decide(world, author, action="accept", *, revision=None, **values):
    revision = revision if revision is not None else world.services.tasks.get_task(author)["revision"]
    body = {"action": action, "expected_revision": revision, **values}
    return world.client.post(f"{GUI_LAUNCH}/{author}/review/decision", headers=world.auth, json=body)


class RunSpy:
    """Counts the launches the services receive, and what each one was asked."""

    def __init__(self, world, monkeypatch):
        self.calls: list[tuple] = []
        real = world.services.executors.run_task

        def run_task(task_id, *args, **kwargs):
            self.calls.append((task_id, args, kwargs))
            return real(task_id, *args, **kwargs)

        monkeypatch.setattr(world.services.executors, "run_task", run_task)


def all_task_ids(world) -> list[str]:
    return sorted(task["id"] for task in world.services.tasks.list_tasks())


# --------------------------------------------------------------------------- the review route

def test_the_review_route_needs_the_token_and_the_confirmation(world):
    author = make_author(world)
    before = all_task_ids(world)
    assert world.client.post(f"{GUI_LAUNCH}/{author}/review", json=review_body()).status_code == 401
    response = world.client.post(f"{GUI_LAUNCH}/{author}/review", headers=world.auth,
                                 json={"executor_id": "copilot_cli", "model": REVIEW_MODEL})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "confirmation_required"
    assert all_task_ids(world) == before
    assert world.fake_cli.calls("copilot") == []


def test_another_app_reviews_a_submitted_task_read_only_and_run_task_is_called_once(world, monkeypatch):
    author = make_author(world)
    spy = RunSpy(world, monkeypatch)
    response = ask(world, author)
    assert response.status_code == 200, response.text
    body = response.json()
    reviewer = review_task_id(author, 1)
    assert body["task_id"] == reviewer and body["author_task_id"] == author and body["created"] is True
    assert len(spy.calls) == 1 and spy.calls[0][0] == reviewer
    assert spy.calls[0][1][:3] == ("copilot_cli", REVIEW_MODEL, None)
    assert spy.calls[0][2]["actor"] == "user:operator"
    task = world.services.tasks.get_task(reviewer)
    assert task["file_scope"] == [] and task["state"] == "submitted"
    assert task["group_id"] == world.services.tasks.get_task(author)["group_id"]
    assert len(world.fake_cli.calls("copilot")) == 1
    assert body["launch"]["executor_id"] == "copilot_cli" and body["status"]["task"]["task_id"] == reviewer
    assert body["status"]["review"] == {"reviews": author}
    assert world.services.tasks.get_task(author)["state"] == "submitted"        # the author waits for the person


def test_the_review_does_not_ask_for_an_editable_folder(world, monkeypatch):
    author = make_author(world)
    spy = RunSpy(world, monkeypatch)
    assert ask(world, author, accept_quota_warning=True).status_code == 200
    assert world.services.tasks.get_task(review_task_id(author, 1))["file_scope"] == []
    assert spy.calls[0][2]["accept_quota_warning"] is True


def test_the_same_app_and_model_is_refused_and_nothing_is_created(world, monkeypatch):
    author = make_author(world)
    spy = RunSpy(world, monkeypatch)
    before = all_task_ids(world)
    response = ask(world, author, executor_id="codex_cli", model=AUTHOR_MODEL)
    assert response.status_code == 422 and response.json()["detail"]["code"] == "same_model_review"
    assert all_task_ids(world) == before and spy.calls == []
    assert len(world.fake_cli.calls("codex")) == 1                  # only the author's own run


def test_the_same_app_with_another_model_is_a_review(world):
    author = make_author(world)
    response = ask(world, author, executor_id="codex_cli", model="gpt-6.2-terra")
    assert response.status_code == 200, response.text
    assert world.services.tasks.get_task(review_task_id(author, 1))["state"] == "submitted"
    assert len(world.fake_cli.calls("codex")) == 2


def test_an_app_without_a_recorded_model_is_the_same_as_itself_without_a_model(world):
    author = make_author(world, model=None)
    assert ask(world, author, executor_id="codex_cli", model=None).status_code == 422
    assert ask(world, author, executor_id="codex_cli", model="gpt-6.2-terra").status_code == 200


def test_an_app_that_is_off_is_refused_before_anything_is_created_and_can_be_asked_again(world):
    author = make_author(world)
    before = all_task_ids(world)
    world.configure({"codex_cli"})                                  # Copilot is off now
    response = ask(world, author)
    assert response.status_code == 409 and response.json()["detail"]["details"]["reason"] == "executor_disabled"
    assert all_task_ids(world) == before and review_task_id(author, 1) not in all_task_ids(world)
    assert not [event for event in world.services.tasks.events() if "review" in event["task_id"] or ""]
    assert world.services.tasks.get_task(author)["state"] == "submitted" and world.fake_cli.calls("copilot") == []
    world.configure({"codex_cli", "copilot_cli"})                   # the person turns it on
    again = ask(world, author)
    assert again.status_code == 200, again.text
    assert again.json()["created"] is True and again.json()["launch"]["outcome"] == "submitted"
    assert len(world.fake_cli.calls("copilot")) == 1


def test_a_refusal_inside_the_start_cancels_only_the_reviewer(world, monkeypatch):
    from multiagent.services import ServiceError
    author = make_author(world)
    real = world.services.executors.run_task

    def refuse(task_id, *args, **kwargs):
        if task_id.endswith("-review-1"):
            raise ServiceError("invalid_state", "quota floor", status=409, details={"reason": "quota_below_launch_floor"})
        return real(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", refuse)
    response = ask(world, author)
    assert response.status_code == 409
    assert world.services.tasks.get_task(review_task_id(author, 1))["status"] == "cancelled"
    assert world.services.tasks.get_task(author)["state"] == "submitted"
    assert world.fake_cli.calls("copilot") == []


def test_a_second_request_does_not_launch_again_and_says_where_the_reviewer_is(world, monkeypatch):
    author = make_author(world)
    assert ask(world, author).status_code == 200
    spy = RunSpy(world, monkeypatch)
    again = ask(world, author)
    assert again.status_code == 200, again.text
    assert again.json()["created"] is False and again.json()["launch"] is None
    assert again.json()["status"]["task"]["task_id"] == review_task_id(author, 1)
    assert spy.calls == [] and len(world.fake_cli.calls("copilot")) == 1
    other = ask(world, author, executor_id="claude_cli", model=None)         # even another app: the attempt has its reviewer
    assert other.status_code == 200 and other.json()["launch"] is None and spy.calls == []


def test_a_retry_while_the_reviewer_runs_is_not_a_second_launch(world, monkeypatch):
    author = make_author(world)
    reviewer = review_task_id(author, 1)
    world.services.review_requests.request_review(author, actor="user:operator")
    world.services.tasks.transition(reviewer, "claim", actor="executor:copilot_cli")
    world.services.tasks.transition(reviewer, "start", actor="executor:copilot_cli")
    spy = RunSpy(world, monkeypatch)
    again = ask(world, author)
    assert again.status_code == 202 and again.json()["launch"] is None and spy.calls == []     # still running: 202
    assert again.json()["status"]["task"]["state"] == "running"


def test_an_author_that_is_not_submitted_or_not_a_launch_is_refused(world):
    author = make_author(world)
    assert ask(world, "gui-executor-" + "0" * 32).status_code == 404
    world.services.tasks.create_group("G", "Group", actor="user", authorized=True)
    world.services.tasks.create_task("G", "plain", "Plain", actor="user")
    assert ask(world, "plain").status_code == 404                   # a task that is no launch of this page
    assert ask(world, review_task_id(author, 1)).status_code == 404
    world.services.tasks.transition(author, "request_changes", actor="user", cause="Again.")
    response = ask(world, author)
    assert response.status_code == 409 and response.json()["detail"]["details"]["reason"] == "author_not_submitted"
    assert review_task_id(author, 1) not in all_task_ids(world)


@pytest.mark.parametrize("values", [{"actor": "agent:x"}, {"executor_id": "nope"}, {"model": "two words"},
                                    {"model": " "}, {"launch_ref": "XYZ"}])
def test_a_bad_body_is_a_422_and_creates_nothing(world, values):
    author = make_author(world)
    before = all_task_ids(world)
    response = world.client.post(f"{GUI_LAUNCH}/{author}/review", headers=world.auth,
                                 json={**review_body(), **values})
    assert response.status_code == 422, response.text
    assert all_task_ids(world) == before and world.fake_cli.calls("copilot") == []


def test_copilot_needs_a_model_before_anything_is_created(world):
    author = make_author(world)
    before = all_task_ids(world)
    response = ask(world, author, model=None)
    assert response.status_code == 422 and response.json()["detail"]["code"] == "model_required"
    assert all_task_ids(world) == before


def test_the_reviewer_with_the_authors_result_ref_asks_for_no_secret_approval(world):
    # SEC-T08: the framework's own result:// ref of the author is not a secret.
    author = make_author(world)
    assert author.startswith("gui-executor-")
    response = ask(world, author)
    assert response.status_code == 200, response.text
    assert response.json()["launch"]["outcome"] == "submitted"
    # SEC-T09: the only approvals are the two launch clicks (the author's and the review's), both spent.
    assert [(item["kind"], item["state"]) for item in world.services.user_approvals._all().values()] == [
        ("executor_launch_click", "consumed")] * 2
    envelope = world.services.envelopes.get_envelope(review_task_id(author, 1))
    assert f"result://{author}/1" in envelope["context_refs"]
    assert len(world.fake_cli.calls("copilot")) == 1


# --------------------------------------------------------------------------- the decision route

def test_the_decision_route_needs_the_token(world):
    author = make_author(world)
    assert ask(world, author).status_code == 200
    body = {"action": "accept", "expected_revision": world.services.tasks.get_task(author)["revision"]}
    assert world.client.post(f"{GUI_LAUNCH}/{author}/review/decision", json=body).status_code == 401
    assert world.services.tasks.get_task(author)["state"] == "submitted"


def test_accept_accepts_the_reviewer_and_then_the_author(world):
    author = make_author(world)
    assert ask(world, author).status_code == 200
    response = decide(world, author, "accept")
    assert response.status_code == 200, response.text
    reviewer = review_task_id(author, 1)
    assert world.services.tasks.get_task(reviewer)["state"] == "accepted"
    assert world.services.tasks.get_task(author)["state"] == "accepted"
    assert response.json()["review_task_id"] == reviewer and response.json()["status"]["task"]["task_id"] == author
    actors = {(event["task_id"], event["actor"]) for event in world.services.tasks.events()
              if event["type"] == "review.approved"}
    assert actors == {(reviewer, "user:operator"), (author, "user:operator")}


def test_request_changes_sends_the_reviewers_result_to_the_authors_next_attempt(world):
    author = make_author(world)
    assert ask(world, author).status_code == 200
    response = decide(world, author, "request_changes", cause="Fix what the reviewer found.")
    assert response.status_code == 200, response.text
    reviewer = review_task_id(author, 1)
    assert world.services.tasks.get_task(reviewer)["state"] == "accepted"
    assert world.services.tasks.get_task(author)["state"] == "needs_changes"
    world.services.tasks.transition(author, "start", actor="user:operator")
    feedback = world.services.envelopes.get_envelope(author)["review_feedback"]
    assert feedback["cause"] == "Fix what the reviewer found."
    assert feedback["result_refs"] and f"{reviewer}" in str(feedback["result_refs"])
    assert response.json()["status"]["turns"][-1]["text"] == "Fix what the reviewer found."


def test_request_changes_needs_the_observations(world):
    author = make_author(world)
    assert ask(world, author).status_code == 200
    for cause in ({}, {"cause": "  "}):
        response = decide(world, author, "request_changes", **cause)
        assert response.status_code == 422 and response.json()["detail"]["details"]["field"] == "cause"
    assert world.services.tasks.get_task(author)["state"] == "submitted"
    assert world.services.tasks.get_task(review_task_id(author, 1))["state"] == "submitted"


def test_a_stale_revision_is_a_409_and_changes_nothing(world):
    author = make_author(world)
    assert ask(world, author).status_code == 200
    stale = world.services.tasks.get_task(author)["revision"] - 1
    for action in ("accept", "request_changes"):
        response = decide(world, author, action, revision=stale, cause="Because.")
        assert response.status_code == 409, response.text
    assert world.services.tasks.get_task(author)["state"] == "submitted"
    assert world.services.tasks.get_task(review_task_id(author, 1))["state"] == "submitted"
    assert not [event for event in world.services.tasks.events() if event["type"].startswith("review.")]


def test_a_decision_needs_a_reviewer_that_finished(world):
    author = make_author(world)
    assert decide(world, author).status_code == 409                          # no reviewer yet
    world.services.review_requests.request_review(author, actor="user:operator")
    response = decide(world, author)
    assert response.status_code == 409 and response.json()["detail"]["details"]["reason"] == "review_not_ready"
    assert world.services.tasks.get_task(author)["state"] == "submitted"


def test_the_decision_takes_no_actor_and_no_other_fields(world):
    author = make_author(world)
    assert ask(world, author).status_code == 200
    revision = world.services.tasks.get_task(author)["revision"]
    for extra in ({"actor": "agent:x"}, {"result_refs": []}, {"action": "reject"}):
        body = {"action": "accept", "expected_revision": revision, **extra}
        response = world.client.post(f"{GUI_LAUNCH}/{author}/review/decision", headers=world.auth, json=body)
        assert response.status_code == 422, (extra, response.text)
    assert world.services.tasks.get_task(author)["state"] == "submitted"


def test_if_the_second_step_fails_the_answer_says_the_reviewer_was_accepted(world, monkeypatch):
    author = make_author(world)
    assert ask(world, author).status_code == 200
    from multiagent.services import tasks as task_service
    real = task_service.review_task

    def flaky(tasks, task_id, action, **kwargs):
        if task_id == author:
            world.services.tasks.transition(author, "request_changes", actor="user", cause="Moved.")
        return real(tasks, task_id, action, **kwargs)

    monkeypatch.setattr(task_service, "review_task", flaky)
    response = decide(world, author, "accept")
    assert response.status_code == 409
    assert response.json()["detail"]["details"]["reviewer_accepted"] is True
    assert world.services.tasks.get_task(review_task_id(author, 1))["state"] == "accepted"
    monkeypatch.setattr(task_service, "review_task", real)


# --------------------------------------------------------------------------- the status

def test_the_author_status_names_its_reviewer_and_its_verdict(world):
    author = make_author(world)
    url = f"{GUI_LAUNCH}/{author}"
    assert world.client.get(url, headers=world.auth).json()["review"] is None
    assert ask(world, author).status_code == 200
    review = world.client.get(url, headers=world.auth).json()["review"]
    assert review == {"task_id": review_task_id(author, 1), "state": "submitted", "executor_id": "copilot_cli",
                      "verdict": None}
    reviewer = review_task_id(author, 1)
    other = world.client.get(f"{GUI_LAUNCH}/{reviewer}", headers=world.auth).json()["review"]
    assert other == {"reviews": author}


def test_the_status_carries_the_verdict_the_reviewer_gave(world):
    author = make_author(world)
    reviewer = review_task_id(author, 1)
    world.services.review_requests.request_review(author, actor="user:operator")
    world.services.tasks.transition(reviewer, "claim", actor="agent:r")
    world.services.tasks.transition(reviewer, "start", actor="agent:r")
    world.services.envelopes.submit_result(reviewer, {"summary": "Looks fine.", "verdict": "ready"}, actor="agent:r")
    review = world.client.get(f"{GUI_LAUNCH}/{author}", headers=world.auth).json()["review"]
    assert review["task_id"] == reviewer and review["state"] == "submitted" and review["verdict"] == "ready"


def test_the_status_of_a_task_that_is_neither_has_review_null(world):
    world.services.tasks.create_group("G", "Group", actor="user", authorized=True)
    world.services.tasks.create_task("G", "plain", "Plain", actor="user")
    assert world.client.get(f"{GUI_LAUNCH}/plain", headers=world.auth).json()["review"] is None


def test_the_launch_that_made_the_other_status_fields_keeps_them(world):
    author = make_author(world)
    status = world.client.get(f"{GUI_LAUNCH}/{author}", headers=world.auth).json()
    assert {"task", "latest_result", "request", "progress", "turns", "review"} <= set(status)
    assert status["request"]["executor_id"] == "codex_cli" and status["request"]["model"] == AUTHOR_MODEL


# --------------------------------------------------------------------------- a recipe as the reviewer (EXA-T21c)

def test_a_recipe_can_review_from_the_gui_and_an_unknown_one_cannot(recipe_world):                # noqa: F811
    world = recipe_world
    pipe = Fake(world.tmp / "pipe", "pipeagent")
    pipe.respond(stdout="Plain text answer.\n")
    store_recipe(world.services, stdin_recipe(pipe.program), HELP_STDIN)
    activate(world.services, RID)
    activate(world.services, "recipe_pipeagent")
    author = recipe_launch(world).json()["task_id"]
    before = sorted(task["id"] for task in world.services.tasks.list_tasks())
    url = f"{GUI_LAUNCH}/{author}/review"
    body = {"executor_id": "recipe_unknown", "model": "fake-model-1", "confirmed": True}
    assert world.client.post(url, headers=world.auth, json=body).status_code == 422
    same = {"executor_id": RID, "model": "fake-model-1", "confirmed": True}
    response = world.client.post(url, headers=world.auth, json=same)
    assert response.status_code == 422 and response.json()["detail"]["code"] == "same_model_review"
    assert sorted(task["id"] for task in world.services.tasks.list_tasks()) == before
    other = {"executor_id": "recipe_pipeagent", "model": "pipe-small", "confirmed": True}
    response = post_launch(world, other, url)
    assert response.status_code == 200, response.text
    assert response.json()["status"]["request"]["executor_label"] == "Pipe agent" and len(pipe.calls()) == 1
    assert world.services.tasks.get_task(review_task_id(author, 1))["file_scope"] == []


def test_the_api_still_refuses_to_launch_a_reviewer_with_a_recipe(recipe_world):                  # noqa: F811
    world = recipe_world
    activate(world.services, RID)
    author = recipe_launch(world).json()["task_id"]
    reviewer = world.services.review_requests.request_review(author, actor="user:operator")["review_task_id"]
    response = world.client.post("/api/v1/executors/run", json={"task_id": reviewer, "executor_id": RID})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "recipe_gui_only"


# --------------------------------------------------------------------------- a cancelled reviewer does not block the attempt

def test_a_cancelled_reviewer_is_replaced_by_a_new_one_of_the_same_attempt(world):
    author = make_author(world)
    services = world.services
    first = review_task_id(author, 1)
    assert services.review_requests.request_review(author, actor="user:operator")["review_task_id"] == first
    services.tasks.transition(first, "cancel", actor="user:operator", cause="refused")
    second = services.review_requests.request_review(author, actor="user:operator")
    assert second == {"review_task_id": review_task_id(author, 1, 2), "author_task_id": author, "author_attempt": 1,
                      "created": True}
    assert second["review_task_id"] == f"{author}-review-1-2"
    assert services.tasks.get_task(first)["status"] == "cancelled"
    assert services.tasks.get_task(second["review_task_id"])["file_scope"] == []
    assert services.review_requests.request_review(author, actor="user:operator") == {**second, "created": False}
    services.tasks.transition(second["review_task_id"], "cancel", actor="user:operator", cause="refused")
    third = services.review_requests.request_review(author, actor="user:operator")
    assert third["review_task_id"] == f"{author}-review-1-3" and third["created"] is True


@pytest.mark.parametrize("stage", ["open", "running", "submitted", "accepted"])
def test_a_reviewer_in_any_other_state_is_returned_unchanged(world, stage):
    author = make_author(world)
    services = world.services
    first = review_task_id(author, 1)
    services.review_requests.request_review(author, actor="user:operator")
    if stage != "open":
        services.tasks.transition(first, "claim", actor="agent:r")
        services.tasks.transition(first, "start", actor="agent:r")
    if stage in {"submitted", "accepted"}:
        services.envelopes.submit_result(first, {"summary": "Fine."}, actor="agent:r")
    if stage == "accepted":
        services.tasks.transition(first, "accept", actor="user:operator")
    again = services.review_requests.request_review(author, actor="user:operator")
    assert again["review_task_id"] == first and again["created"] is False
    assert [task for task in all_task_ids(world) if "-review-" in task] == [first]


def test_a_closed_group_or_an_unsubmitted_author_still_blocks_a_new_reviewer(world):
    author = make_author(world)
    services = world.services
    first = review_task_id(author, 1)
    services.review_requests.request_review(author, actor="user:operator")
    services.tasks.transition(first, "cancel", actor="user:operator", cause="refused")
    services.tasks.transition(author, "request_changes", actor="user", cause="Again.")
    with pytest.raises(Exception) as caught:
        services.review_requests.request_review(author, actor="user:operator")
    assert caught.value.code == "invalid_state"


def test_after_a_refusal_in_the_start_a_second_post_creates_and_launches_a_new_reviewer(world, monkeypatch):
    from multiagent.services import ServiceError
    author = make_author(world)
    real = world.services.executors.run_task
    refusing = {"on": True}

    def refuse(task_id, *args, **kwargs):
        if refusing["on"] and "-review-" in task_id:
            raise ServiceError("invalid_state", "quota floor", status=409, details={"reason": "quota_below_launch_floor"})
        return real(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", refuse)
    assert ask(world, author).status_code == 409
    first = review_task_id(author, 1)
    assert world.services.tasks.get_task(first)["status"] == "cancelled"
    refusing["on"] = False
    response = ask(world, author)
    assert response.status_code == 200, response.text
    second = f"{author}-review-1-2"
    assert response.json()["task_id"] == second and response.json()["created"] is True
    assert response.json()["launch"]["outcome"] == "submitted"
    assert world.services.tasks.get_task(first)["status"] == "cancelled"
    status = world.client.get(f"{GUI_LAUNCH}/{author}", headers=world.auth).json()
    assert status["review"]["task_id"] == second and status["review"]["state"] == "submitted"
    assert world.client.get(f"{GUI_LAUNCH}/{second}", headers=world.auth).json()["review"] == {"reviews": author}
    assert world.client.get(f"{GUI_LAUNCH}/{first}", headers=world.auth).json()["review"] == {"reviews": author}
    assert decide(world, author, "accept").status_code == 200           # the decision reads the newest reviewer


# --------------------------------------------------------------------------- adjustment 3: the current attempt, and a race

def second_attempt(world, author):
    """Review attempt 1 with changes asked, then the author submits attempt 2."""
    assert ask(world, author).status_code == 200
    assert decide(world, author, "request_changes", cause="Fix it.").status_code == 200
    world.services.tasks.transition(author, "start", actor="user:operator")
    world.services.envelopes.submit_result(author, {"summary": "Second try."}, actor="user:operator")
    task = world.services.tasks.get_task(author)
    assert task["attempt"] == 2 and task["state"] == "submitted"


def test_a_review_of_the_second_attempt_is_made_and_launched_not_the_old_one_returned(world):
    author = make_author(world)
    second_attempt(world, author)
    response = ask(world, author)
    assert response.status_code == 200, response.text
    assert response.json()["task_id"] == f"{author}-review-2" and response.json()["created"] is True
    assert response.json()["launch"]["outcome"] == "submitted"
    assert world.services.tasks.get_task(f"{author}-review-2")["state"] == "submitted"


def test_the_decision_never_applies_the_review_of_an_older_attempt(world):
    author = make_author(world)
    second_attempt(world, author)
    response = decide(world, author, "accept")
    assert response.status_code == 409 and response.json()["detail"]["details"]["reason"] == "review_not_ready"
    assert world.services.tasks.get_task(author)["state"] == "submitted"


def test_a_start_that_fails_after_someone_else_started_the_reviewer_does_not_cancel_it(world, monkeypatch):
    from multiagent.services import ServiceError
    author = make_author(world)
    reviewer = review_task_id(author, 1)

    def raced(task_id, *args, **kwargs):
        world.services.tasks.transition(task_id, "claim", actor="user:operator")      # the other request started it
        world.services.tasks.transition(task_id, "start", actor="user:operator")
        raise ServiceError("invalid_state", "already running", status=409, details={"reason": "task_not_ready"})

    monkeypatch.setattr(world.services.executors, "run_task", raced)
    response = ask(world, author)
    assert response.status_code == 202, response.text
    assert response.json()["launch"] is None and response.json()["status"]["task"]["state"] == "running"
    assert world.services.tasks.get_task(reviewer)["state"] == "running"
