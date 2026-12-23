# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T14: the one-use click of a review chain covers everything the person confirmed, and nothing else.

1. The two quota settings that the plan freezes are part of the click. 2. The plan freezes the values the click was bound
to, without a second read; a folder or permission that changed after the click was spent saves no plan. 3. «Accept the
warning and go on» may name the warning on the screen, and another one is refused. 4. A click that could not serve is
neither asked nor spent, and the same is checked again after it. 5. An accepted warning keeps who decided the click.
6. A plain review never moves an open chain. 7. A reviewer that started meanwhile opens no chain and is not launched
again. The apps are the fakes of ``test_gui_executor_launch``: no real CLI is started and no quota is spent."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from launch_click_helpers import approve_click, click_request
from multiagent.services import ServiceError
from test_executor_antigravity import MODEL
from test_executor_services import codex_out, copilot_out
from test_gui_executor_launch import allow_write, launch_body, post_launch, register_folder
from test_orq_t71b import AUTHOR_MODEL, GUI_LAUNCH, REVIEW_MODEL, make_author, world  # noqa: F401  (fixture)
from test_orq_t72a import wait_chain
from test_orq_t73a_backend import (AGY, COPILOT, LAUNCH_FLOOR, PAUSE_FLOOR, Script, agy, ask_chain,  # noqa: F401
                                   chain_to_warning, events_of, result)
from test_orq_t75 import WAITING, click_continue, where
from test_orq_t76 import DONE, follow_up, plans, resume_outside, state_of

CHAIN = {"confirmed": True, "executor_id": COPILOT, "model": REVIEW_MODEL, "analyze": True, "rounds": 1}
PLAIN = {"confirmed": True, "executor_id": COPILOT, "model": REVIEW_MODEL}


def review_path(author) -> str:
    return f"{GUI_LAUNCH}/{author}/review"


def continue_path(author) -> str:
    return f"{GUI_LAUNCH}/{author}/chain/continue"


def send(world, path, body):
    response = world.client.post(path, headers=world.auth, json=body)
    wait_chain()
    return response


def asked_click(world, path, body) -> str:
    """The first POST: it asks for the click; the person approves it. Returns the approval, not spent yet."""
    details = click_request(send(world, path, body))
    assert details is not None
    return approve_click(world.services, details)


def clicks(world) -> int:
    """How many launch clicks were ever asked."""
    return len([event for event in events_of(world, "user_approval.requested")
                if event["payload"]["kind"] == "executor_launch_click"])


def refused(response) -> dict:
    assert response.status_code == 409, response.text
    return response.json()["detail"]


def assert_void_click(world, response, approval_id):
    detail = refused(response)
    assert (detail["code"], detail["details"]["reason"], detail["details"]["cause"]) == (
        "invalid_state", "user_click_required", "approval_not_valid"), detail
    assert world.services.user_approvals.peek(approval_id)["state"] == "approved"


def after_the_click_is_spent(world, monkeypatch, action) -> list:
    """Run ``action`` once, right after a click was spent and before the operation it allows."""
    approvals, done = world.services.user_approvals, []
    real = approvals.consume_within

    def consume(*args, **kwargs):
        answer = real(*args, **kwargs)
        if answer == "consumed" and not done:
            done.append(True)
            action()
        return answer

    monkeypatch.setattr(approvals, "consume_within", consume)
    return done


def ready_apps(world, verdict="ready"):
    world.fake_cli.set("codex", stdout=codex_out(result(verdict)))
    world.fake_cli.set("copilot", stdout=copilot_out(result(verdict)))


def folder_author(world, tmp_path) -> tuple[str, str]:
    folder_id = register_folder(world, tmp_path / "workspace")
    response = post_launch(world, launch_body("codex_cli", model=AUTHOR_MODEL, folder_id=folder_id))
    assert response.status_code == 200, response.text
    return response.json()["task_id"], folder_id


def task_ids(world) -> set[str]:
    return {task["id"] for task in world.services.tasks.list_tasks()}


def lose_coordination(world, monkeypatch):
    chain = world.services.review_chain
    chain.close()
    chain._started = True                                      # another server holds the lock of this store
    assert not chain.coordinator


# --------------------------------------------------------------------------- 1: the two quota settings are in the click

@pytest.mark.parametrize("setting, mode", [("chain-quota-warning", "accept_on_confirm"),
                                           ("chain-quota-accept-scope", "whole_chain")])
def test_chain_click_is_void_once_a_quota_setting_changed(world, setting, mode):
    author = make_author(world)
    path = review_path(author)
    approval = asked_click(world, path, CHAIN)
    saved = world.client.put(f"/gui/api/settings/{setting}", headers=world.auth, json={"mode": mode})
    assert saved.status_code == 200 and saved.json()["mode"] == mode, saved.text
    calls = len(world.fake_cli.calls())
    assert_void_click(world, send(world, path, {**CHAIN, "approval_id": approval}), approval)
    assert world.services.review_chain.status(author) is None
    assert len(world.fake_cli.calls()) == calls and task_ids(world) == {author}


def test_the_same_quota_settings_saved_again_keep_the_click(world):
    ready_apps(world)
    author = make_author(world)
    approval = asked_click(world, review_path(author), CHAIN)
    world.client.put("/gui/api/settings/chain-quota-warning", headers=world.auth, json={"mode": "ask"})
    response = send(world, review_path(author), {**CHAIN, "approval_id": approval})
    assert response.status_code == 200, response.text
    assert where(world, author) == DONE


# --------------------------------------------------------------------------- 2: the plan freezes what the click was bound to

@pytest.mark.parametrize("change", ["quota_warning_policy", "quota_accept_scope", "continuity"])
def test_a_setting_changed_after_the_click_was_spent_is_not_frozen(world, monkeypatch, change):
    ready_apps(world)
    author, settings = make_author(world), world.services.gui_settings
    confirmed = {"quota_warning_policy": settings.chain_quota_warning()["mode"],
                 "quota_accept_scope": settings.chain_quota_accept_scope()["mode"],
                 "continuity": settings.resolve("continuity")}
    assert confirmed["quota_warning_policy"] == "ask" and confirmed["quota_accept_scope"] == "one_step"
    real_resolve = settings.resolve

    def alter():
        if change == "quota_warning_policy":
            settings.set_chain_quota_warning("accept_on_confirm")
        elif change == "quota_accept_scope":
            settings.set_chain_quota_accept_scope("whole_chain")
        else:
            monkeypatch.setattr(settings, "resolve", lambda kind: {**real_resolve(kind), "mode": "auto"}
                                if kind == "continuity" else real_resolve(kind))

    done = after_the_click_is_spent(world, monkeypatch, alter)
    response = post_launch(world, CHAIN, review_path(author))
    wait_chain()
    assert done and response.status_code == 200, response.text
    plan = world.services.review_chain.status(author)["plan"]
    assert {key: plan[key] for key in confirmed} == confirmed


@pytest.mark.parametrize("change", ["permission", "path", "removed"])
def test_a_folder_changed_after_the_click_was_spent_saves_no_plan_and_starts_nothing(world, monkeypatch, tmp_path,
                                                                                    change):
    author, folder_id = folder_author(world, tmp_path)
    folders = world.services.project_folders
    real_folder = folders.resolve_for_launch

    def alter():
        if change == "permission":
            allow_write(world, folder_id)
        elif change == "path":
            monkeypatch.setattr(folders, "resolve_for_launch",
                                lambda folder: {**real_folder(folder), "path": str(tmp_path / "elsewhere")})
        else:
            def gone(folder):
                raise ServiceError("not_found", "Folder not found.", status=404)
            monkeypatch.setattr(folders, "resolve_for_launch", gone)

    calls = len(world.fake_cli.calls())
    done = after_the_click_is_spent(world, monkeypatch, alter)
    detail = refused(post_launch(world, CHAIN, review_path(author)))
    wait_chain()
    # The chat already has a text for this cause, and keeps what the person wrote.
    assert done and (detail["details"]["reason"], detail["details"]["cause"]) == ("user_click_required", "request_changed")
    assert world.services.review_chain.status(author) is None and plans(world, author) == []
    assert task_ids(world) == {author} and len(world.fake_cli.calls()) == calls


def test_a_folder_changed_after_the_click_does_not_start_the_reviewer_of_an_open_plan(world, monkeypatch, tmp_path):
    """The same plan was already saved and its reviewer never started: the click takes it on only for the folder confirmed."""
    author, folder_id = folder_author(world, tmp_path)
    chain = world.services.review_chain
    chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL, actor="user:operator", rounds=1)
    before, calls = chain.status(author), len(world.fake_cli.calls())
    done = after_the_click_is_spent(world, monkeypatch, lambda: allow_write(world, folder_id))
    detail = refused(post_launch(world, CHAIN, review_path(author)))
    wait_chain()
    assert done and (detail["details"]["reason"], detail["details"]["cause"]) == ("user_click_required", "request_changed")
    assert chain.status(author) == before and len(plans(world, author)) == 1
    assert task_ids(world) == {author} and len(world.fake_cli.calls()) == calls


def test_the_plan_of_another_service_still_reads_the_values_of_now(world, tmp_path):
    author, folder_id = folder_author(world, tmp_path)
    world.services.gui_settings.set_chain_quota_warning("accept_on_confirm")
    world.services.gui_settings.set_chain_quota_accept_scope("whole_chain")
    allow_write(world, folder_id)
    plan = world.services.review_chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL,
                                            actor="user:operator")["plan"]
    assert (plan["quota_warning_policy"], plan["quota_accept_scope"]) == ("accept_on_confirm", "whole_chain")
    assert (plan["folder_id"], plan["permission"]) == (folder_id, "write")
    assert plan["folder_path"] == world.services.project_folders.resolve_for_launch(folder_id)["path"]
    assert plan["continuity"] == world.services.gui_settings.resolve("continuity")


def test_an_open_plan_with_other_settings_is_not_the_one_confirmed_now(world):
    """A plan left open before its reviewer started froze ``accept_on_confirm``; now the person confirms «ask»."""
    chain, settings = world.services.review_chain, world.services.gui_settings
    author = make_author(world)
    settings.set_chain_quota_warning("accept_on_confirm")
    chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL, actor="user:operator", rounds=1)
    before, calls = chain.status(author), len(world.fake_cli.calls())
    settings.set_chain_quota_warning("ask")
    detail = refused(post_launch(world, CHAIN, review_path(author)))
    assert detail["details"]["reason"] == "chain_plan_differs"
    assert chain.status(author) == before and len(world.fake_cli.calls()) == calls
    settings.set_chain_quota_warning("accept_on_confirm")      # the very plan: the same confirmation takes it on
    ready_apps(world)
    assert post_launch(world, CHAIN, review_path(author)).status_code == 200
    wait_chain()
    assert where(world, author) == DONE and len(plans(world, author)) == 1


# --------------------------------------------------------------------------- 3: the warning that was on the screen

def seen_of(world, author) -> dict:
    """The warning as the launch status gives it to the chat."""
    chain = world.client.get(f"{GUI_LAUNCH}/{author}", headers=world.auth).json()["chain"]
    return {**{key: chain["quota_warning"][key] for key in ("task_id", "attempt_seq", "pause_seq")},
            "round": chain["round"], "remaining_percent": chain["quota_remaining_percent"]}


@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
@pytest.mark.parametrize("change", ["task_id", "attempt_seq", "pause_seq", "round", "remaining_percent"])
def test_another_warning_than_the_one_shown_asks_no_click_and_starts_nothing(agy, monkeypatch, percent, change):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", percent)
    seen = seen_of(world, author)
    assert seen["remaining_percent"] == percent
    other = {**seen, change: author if change == "task_id" else (seen[change] or 0) + 1}
    before, launched, asked = chain.status(author), len(script.calls), clicks(world)
    detail = refused(send(world, continue_path(author), {"confirmed": True, "seen": other}))
    assert detail["code"] == "chain_step_changed" and detail["details"]["stop"] == "quota_warning"
    assert clicks(world) == asked and chain.status(author) == before and len(script.calls) == launched

    # A browser writes 8.0 as ``8``: the same percent.
    response = post_launch(world, {"confirmed": True, "seen": {**seen, "remaining_percent": int(percent)}},
                           continue_path(author))
    wait_chain()
    assert response.status_code == 202, response.text
    assert where(world, author) == DONE


def test_a_late_tab_does_not_accept_the_next_warning(agy, monkeypatch):
    """Two tabs show the warning of the change (12 %); one accepts it and the chain stops at the analysis (8 %)."""
    world, chain = agy, agy.services.review_chain
    author = make_author(world, AGY, MODEL)
    script = Script(world, monkeypatch, quota={"author": [LAUNCH_FLOOR, LAUNCH_FLOOR], "analysis": [PAUSE_FLOOR]},
                    verdicts={"review": ["needs_changes"]})
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=1).status_code == 200
    late = seen_of(world, author)
    assert click_continue(world, author).status_code == 202
    waiting, launched, asked = chain.status(author), len(script.calls), clicks(world)
    assert waiting["quota_warning"]["step"] == "analyzing" and waiting["quota_remaining_percent"] == PAUSE_FLOOR
    detail = refused(send(world, continue_path(author), {"confirmed": True, "seen": late}))
    assert detail["code"] == "chain_step_changed"
    assert (chain.status(author), len(script.calls), clicks(world)) == (waiting, launched, asked)


def test_the_seen_warning_is_part_of_the_click(agy, monkeypatch):
    world = agy
    author, script = chain_to_warning(world, monkeypatch, "reviewing", LAUNCH_FLOOR)
    seen, launched = seen_of(world, author), len(script.calls)
    approval = asked_click(world, continue_path(author), {"confirmed": True, "seen": seen})
    response = send(world, continue_path(author), {"confirmed": True, "approval_id": approval})
    assert_void_click(world, response, approval)
    assert len(script.calls) == launched and where(world, author) == WAITING
    # A percent that changes between the click and the retry (the same stop otherwise) is not what was approved either.
    monkeypatch.setattr(world.services.review_chain, "_remaining_percent", lambda _warning: 3.0)
    response = send(world, continue_path(author), {"confirmed": True, "approval_id": approval,
                                                   "seen": {**seen, "remaining_percent": 3}})
    assert_void_click(world, response, approval)
    assert len(script.calls) == launched and where(world, author) == WAITING


@pytest.mark.parametrize("seen", [{}, {"task_id": "x"}, {"remaining_percent": True}, {"remaining_percent": "8"},
                                   {"remaining_percent": 101}, {"extra": 1}, {"attempt_seq": "1"}])
def test_a_malformed_seen_warning_is_a_422(agy, monkeypatch, seen):
    world = agy
    author, script = chain_to_warning(world, monkeypatch, "reviewing", LAUNCH_FLOOR)
    body = {**seen_of(world, author), **seen} if len(seen) == 1 and "task_id" not in seen else seen
    launched, asked = len(script.calls), clicks(world)
    assert send(world, continue_path(author), {"confirmed": True, "seen": body}).status_code == 422
    assert len(script.calls) == launched and clicks(world) == asked


# --------------------------------------------------------------------------- 4: no click for what cannot start

def refuse_review(world, monkeypatch, author, cause) -> str:
    """Leave the review of ``author`` in a state that ``plan()`` refuses; returns the reason."""
    if cause == "author_not_submitted":
        world.services.tasks.transition(author, "request_changes", actor="user:operator", cause="More work")
    elif cause == "no_result":
        monkeypatch.setattr(world.services.review_requests, "_result", lambda _task_id, _attempt: None)
    elif cause == "chain_plan_differs":
        world.services.review_chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL, actor="user:operator",
                                         rounds=5)
    else:
        lose_coordination(world, monkeypatch)
    return cause


def reason_of(detail) -> str:
    return detail["code"] if detail["code"] != "invalid_state" else detail["details"]["reason"]


@pytest.mark.parametrize("cause, body", [
    ("chain_coordinator_busy", CHAIN), ("author_not_submitted", CHAIN), ("no_result", CHAIN), ("chain_plan_differs", CHAIN),
    ("author_not_submitted", PLAIN), ("no_result", PLAIN)])
def test_a_review_that_cannot_start_asks_no_click(world, monkeypatch, cause, body):
    author = make_author(world)
    refuse_review(world, monkeypatch, author, cause)
    asked, saved, calls = clicks(world), len(plans(world, author)), len(world.fake_cli.calls())
    assert reason_of(refused(send(world, review_path(author), body))) == cause
    assert clicks(world) == asked and len(plans(world, author)) == saved
    assert len(world.fake_cli.calls()) == calls and task_ids(world) == {author}


@pytest.mark.parametrize("cause, body", [
    ("chain_coordinator_busy", CHAIN), ("author_not_submitted", CHAIN), ("no_result", CHAIN), ("chain_plan_differs", CHAIN),
    ("author_not_submitted", PLAIN), ("no_result", PLAIN), ("chain_plan_differs", PLAIN)])
def test_a_review_is_checked_again_after_the_click(world, monkeypatch, cause, body):
    author = make_author(world)
    calls = len(world.fake_cli.calls())
    done = after_the_click_is_spent(world, monkeypatch, lambda: refuse_review(world, monkeypatch, author, cause))
    response = post_launch(world, body, review_path(author))
    wait_chain()
    assert done and reason_of(refused(response)) == cause
    assert len(plans(world, author)) == (1 if cause == "chain_plan_differs" else 0)
    assert len(world.fake_cli.calls()) == calls and task_ids(world) == {author}


def test_a_plain_review_needs_no_coordinator(world, monkeypatch):
    ready_apps(world)
    author = make_author(world)
    lose_coordination(world, monkeypatch)
    assert post_launch(world, PLAIN, review_path(author)).status_code == 200


@pytest.mark.parametrize("cause, code, stop", [("chain_coordinator_busy", "chain_coordinator_busy", "quota_warning"),
                                               ("author_moved", "chain_step_changed", "out_of_plan"),
                                               ("app_off", "invalid_state", "quota_warning"),
                                               ("not_the_last_attempt", "chain_step_changed", "quota_warning")])
def test_a_warning_that_cannot_be_accepted_asks_no_click(agy, monkeypatch, cause, code, stop):
    world = agy
    author, script = chain_to_warning(world, monkeypatch, "reviewing", LAUNCH_FLOOR)
    if cause == "not_the_last_attempt":
        chain = world.services.review_chain
        warning = chain.status(author)["quota_warning"]
        chain._write(author, "review_chain.state", {"step": "waiting_person", "stop": "quota_warning", "detail": None,
                                                    "quota_warning": {**warning, "attempt_seq": warning["attempt_seq"] + 1}})
    elif cause == "chain_coordinator_busy":
        lose_coordination(world, monkeypatch)
    elif cause == "author_moved":
        world.services.tasks.transition(author, "request_changes", actor="user:operator", cause="More work")
    else:
        world.configure({"codex_cli", "copilot_cli", "claude_cli"})
    launched, asked = len(script.calls), clicks(world)
    detail = refused(send(world, continue_path(author), {"confirmed": True}))
    assert detail["code"] == code, detail
    assert clicks(world) == asked and len(script.calls) == launched
    assert where(world, author) == ("waiting_person", stop)


def test_the_percent_is_checked_again_after_the_click(agy, monkeypatch):
    world = agy
    author, script = chain_to_warning(world, monkeypatch, "reviewing", LAUNCH_FLOOR)
    launched, chain = len(script.calls), world.services.review_chain
    done = after_the_click_is_spent(world, monkeypatch,
                                    lambda: monkeypatch.setattr(chain, "_remaining_percent", lambda _warning: 3.0))
    detail = refused(click_continue(world, author))
    assert done and detail["code"] == "chain_step_changed"
    assert len(script.calls) == launched and where(world, author) == WAITING


def test_a_folder_out_of_reach_asks_no_click_and_leaves_the_chain_waiting(agy, monkeypatch, tmp_path):
    """A removable drive that is away for a moment: with the token alone nothing stops, and the warning can be accepted later."""
    world = agy
    author, _folder_id = folder_author(world, tmp_path)
    script = Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR]})
    ask_chain(world, author)
    assert where(world, author) == WAITING
    before, launched, asked = world.services.review_chain.status(author), len(script.calls), clicks(world)
    (tmp_path / "workspace").rename(tmp_path / "away")
    detail = refused(send(world, continue_path(author), {"confirmed": True}))
    assert (detail["code"], detail["details"]["reason"]) == ("invalid_state", "folder_unavailable")
    assert clicks(world) == asked and len(script.calls) == launched
    assert world.services.review_chain.status(author) == before
    (tmp_path / "away").rename(tmp_path / "workspace")
    assert click_continue(world, author).status_code == 202 and where(world, author) == DONE


def test_the_warning_is_checked_again_after_the_click(agy, monkeypatch):
    world = agy
    author, script = chain_to_warning(world, monkeypatch, "reviewing", LAUNCH_FLOOR)
    launched = len(script.calls)
    done = after_the_click_is_spent(world, monkeypatch, lambda: world.services.tasks.transition(
        author, "request_changes", actor="user:operator", cause="More work"))
    detail = refused(click_continue(world, author))
    assert done and (detail["code"], detail["details"]["stop"]) == ("chain_step_changed", "out_of_plan")
    assert len(script.calls) == launched


def test_the_token_alone_does_not_take_on_a_step_delivered_elsewhere(agy, monkeypatch):
    """Another process resumed the step: the chain goes on only with the person's click."""
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", PAUSE_FLOOR)
    lose_coordination(world, monkeypatch)
    resume_outside(world)
    chain.close()
    chain.start_and_reconcile()
    waiting, launched, asked = chain.status(author), len(script.calls), clicks(world)
    assert (waiting["step"], waiting["stop"]) == WAITING
    assert click_request(send(world, continue_path(author), {"confirmed": True})) is not None
    assert clicks(world) == asked + 1
    assert chain.status(author) == waiting and len(script.calls) == launched
    script.quota.clear()
    assert click_continue(world, author).status_code == 202 and where(world, author) == DONE


# --------------------------------------------------------------------------- 5: who accepted

@pytest.mark.parametrize("scope", ["one_step", "whole_chain"])
def test_an_accepted_warning_keeps_who_decided_the_click_and_its_approval(agy, monkeypatch, scope):
    world, chain = agy, agy.services.review_chain
    world.services.gui_settings.set_chain_quota_accept_scope(scope)
    author, script = chain_to_warning(world, monkeypatch, "reviewing", PAUSE_FLOOR)
    approval = asked_click(world, continue_path(author), {"confirmed": True})
    response = send(world, continue_path(author), {"confirmed": True, "approval_id": approval})
    assert response.status_code == 202, response.text
    accepted = [event["payload"] for event in chain._events(author) if event["payload"].get("accepted_by")]
    assert len(accepted) == 1
    who = {"accepted_by": "user:operator", "decided_by": "user:gui", "approval_id": approval}
    assert {key: accepted[0].get(key) for key in who} == who
    reach = accepted[0]["quota_acceptance"]
    if scope == "one_step":
        assert reach is None
    else:
        assert {key: reach.get(key) for key in who} == who
    assert world.services.user_approvals.peek(approval)["state"] == "consumed"
    assert script.of(chain.status(author)["reviewer_task_id"])[-1]["actor"] == "system:review_chain"   # as before


# --------------------------------------------------------------------------- 6: a plain review and an open chain

def test_a_plain_review_never_moves_an_open_chain(world):
    """A chain of 5 rounds is open and its reviewer never started; a plain review of the same app and model is asked."""
    chain = world.services.review_chain
    author = make_author(world)
    chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL, actor="user:operator", rounds=5)
    ready_apps(world, "needs_changes")
    before, asked, calls = chain.status(author), clicks(world), len(world.fake_cli.calls())
    detail = refused(send(world, review_path(author), PLAIN))
    assert detail["code"] == "invalid_state" and detail["details"]["reason"] == "chain_plan_differs"
    assert clicks(world) == asked and chain.status(author) == before
    assert len(world.fake_cli.calls()) == calls and task_ids(world) == {author}
    assert world.services.tasks.get_task(author)["attempt"] == 1


def test_a_plain_review_gets_the_reviewer_of_the_chain_that_already_started(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR]})
    assert ask_chain(world, author).status_code == 409 and where(world, author) == WAITING
    before, launched, asked = chain.status(author), len(script.calls), clicks(world)
    response = send(world, review_path(author), PLAIN)
    assert response.status_code == 200, response.text
    assert (response.json()["created"], response.json()["launch"]) == (False, None)
    assert response.json()["task_id"] == f"{author}-review-1"
    assert chain.status(author) == before and len(script.calls) == launched and clicks(world) == asked


def test_a_plain_review_works_after_the_chain_ended(world):
    ready_apps(world)
    author = make_author(world)
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL).status_code == 200
    follow_up(world, author)
    ended = world.services.review_chain.status(author)
    response = post_launch(world, PLAIN, review_path(author))
    wait_chain()
    assert response.status_code == 200 and response.json()["task_id"] == f"{author}-review-2", response.text
    assert world.services.review_chain.status(author) == ended


# --------------------------------------------------------------------------- 7: the reviewer started before the plan

@pytest.mark.parametrize("body", [CHAIN, PLAIN], ids=["chain", "plain"])
@pytest.mark.parametrize("earlier", [None, "ended"])
@pytest.mark.parametrize("ending", ["delivered", "paused"])
def test_a_reviewer_that_started_after_the_click_opens_no_chain_and_is_not_launched_again(agy, monkeypatch, body, earlier,
                                                                                        ending):
    """Another request started the reviewer between this click and its plan: it is answered as it is."""
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch)
    if earlier:
        assert ask_chain(world, author, COPILOT, REVIEW_MODEL).status_code == 200
        follow_up(world, author)
    reviewer = f"{author}-review-{world.services.tasks.get_task(author)['attempt']}"
    before, saved = chain.status(author), len(plans(world, author))
    assert (before is None) == (earlier is None)

    def other_tab():
        world.services.review_requests.request_review(author, actor="user:operator")
        script.quota["review"] = [LAUNCH_FLOOR if ending == "paused" else 100]
        world.services.executors.run_task(reviewer, AGY, MODEL, actor="user:operator")

    done = after_the_click_is_spent(world, monkeypatch, other_tab)
    response = post_launch(world, body, review_path(author))
    wait_chain()
    assert done and response.status_code == 200, response.text
    answer = response.json()
    assert (answer["task_id"], answer["created"], answer["launch"], answer["limit"]) == (reviewer, False, None, None)
    assert len(script.of(reviewer)) == 1                       # the other tab's launch, and no other
    assert state_of(world, reviewer) == ("paused" if ending == "paused" else "submitted")
    assert chain.status(author) == before and len(plans(world, author)) == saved


# --------------------------------------------------------------------------- no path is weaker

def test_two_sends_of_one_chain_click_launch_one_reviewer(world):
    ready_apps(world)
    author = make_author(world)
    approval = asked_click(world, review_path(author), CHAIN)
    calls, barrier = len(world.fake_cli.calls("copilot")), Barrier(2)

    def once():
        barrier.wait()
        return world.client.post(review_path(author), headers=world.auth, json={**CHAIN, "approval_id": approval})

    with ThreadPoolExecutor(2) as pool:
        replies = [job.result(timeout=60) for job in [pool.submit(once), pool.submit(once)]]
    wait_chain()
    assert any(reply.status_code == 200 and reply.json()["launch"] for reply in replies)
    assert len(world.fake_cli.calls("copilot")) == calls + 1 and len(plans(world, author)) == 1


def test_a_click_for_a_plain_review_does_not_confirm_a_chain_nor_accept_a_warning(agy, monkeypatch):
    world = agy
    author, script = chain_to_warning(world, monkeypatch, "analyzing", LAUNCH_FLOOR)
    other = make_author(world)
    approval = asked_click(world, review_path(other), PLAIN)
    launched = len(script.calls)
    assert_void_click(world, send(world, review_path(other), {**CHAIN, "approval_id": approval}), approval)
    assert_void_click(world, send(world, continue_path(author), {"confirmed": True, "approval_id": approval}), approval)
    assert len(script.calls) == launched and where(world, author) == WAITING and plans(world, other) == []
