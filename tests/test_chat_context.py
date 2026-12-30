# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Contract tests for a linked GUI executor chat."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from test_gui_executor_launch import GUI_LAUNCH, world  # noqa: F401
from multiagent.schema_utils import estimate_tokens_conservative
from multiagent.secret_gate import scan_text
from multiagent.services.chat_context import CONTEXT_SEPARATOR, ChatContextServices
from multiagent.services.errors import ServiceError
from multiagent.services.review_requests import review_task_id
from multiagent.services.session_titles import short_title


OLD = "a" * 32
NEW = "b" * 32
OLD_ID = f"gui-executor-{OLD}"


def author(world, *, objective="Explain the project."):
    world.services.tasks.create_group(f"GuiExec-{OLD}", "Chat", actor="user:operator", authorized=True)
    return world.services.tasks.create_task(f"GuiExec-{OLD}", OLD_ID, "Chat", actor="user:operator",
                                            objective=objective)


def finished(world, *, objective="Explain the project."):
    author(world, objective=objective)
    store = world.services.tasks.store
    with store.transaction() as conn:
        task = store.get_task(OLD_ID, conn=conn)
        store.update_task(conn, OLD_ID, expected_revision=task["revision"], state="submitted", attempt=1)


def set_task(world, task_id=OLD_ID, **fields):
    store = world.services.tasks.store
    with store.transaction() as conn:
        task = store.get_task(task_id, conn=conn)
        store.update_task(conn, task_id, expected_revision=task["revision"], **fields)


def context(world, **params):
    return world.client.get(f"{GUI_LAUNCH}/{OLD_ID}/context", headers=world.auth, params=params)


def link(world, task, *, mode="none", message_chars=None, expected_revision=None):
    return world.client.post(f"{GUI_LAUNCH}/{OLD_ID}/continue-link", headers=world.auth, json={
        "launch_ref": NEW, "mode": mode, "message_chars": message_chars if message_chars is not None else len(task),
        "task": task, "executor_id": "codex_cli", "model": None,
        "expected_revision": expected_revision if expected_revision is not None else world.services.tasks.get_task(OLD_ID)["revision"],
    })


def test_context_requires_the_page_token(world):
    response = world.client.get(f"{GUI_LAUNCH}/gui-executor-{'a' * 32}/context")
    assert response.status_code == 401


def test_context_rejects_non_author_tasks(world):
    for task_id in ("other", f"gui-executor-{'a' * 32}-review-1"):
        for suffix in ("/context", "/continue-link", "/stop-waiting"):
            path = f"{GUI_LAUNCH}/{task_id}{suffix}"
            payload = ({"expected_revision": 1} if suffix == "/stop-waiting" else {
                "launch_ref": NEW, "mode": "none", "message_chars": 5, "task": "Hello",
                "executor_id": "codex_cli", "expected_revision": 1})
            response = (world.client.get(path, headers=world.auth) if suffix == "/context"
                        else world.client.post(path, headers=world.auth, json=payload))
            assert response.status_code == 404


def test_summary_and_full_are_deterministic_and_share_the_token_estimator(world):
    author(world)
    first = context(world).json()
    second = context(world).json()
    assert first == second
    assert first["can_switch"] == {"ok": False, "reason": "running"}
    assert first["summary"] is None and first["full"] is None


def test_finished_chat_has_the_same_turns_as_launch_status_and_a_bounded_summary(world):
    finished(world, objective="Explain the project. " + "a " * 1900)
    chat = ChatContextServices(world.services)
    shown = world.client.get(f"{GUI_LAUNCH}/{OLD_ID}", headers=world.auth).json()["turns"]
    assert chat.chat_turns(OLD_ID) == shown
    data = context(world).json()
    assert data["can_switch"] == {"ok": True, "reason": None}
    assert data["summary"]["chars"] <= 2500
    assert data["summary"]["tokens_estimated"] == estimate_tokens_conservative(data["summary"]["text"])
    assert data["full"]["tokens_estimated"] == estimate_tokens_conservative(data["full"]["text"])
    assert data["full"]["turns"] == 1
    assert data["summary"]["text"].endswith("…")


def test_secrets_are_masked_at_the_start_middle_and_after_a_newline(world):
    secret = "sk-" + "A1b2C3d4" * 4
    finished(world, objective=f"{secret}\nMiddle {secret}\n{secret}")
    data = context(world).json()
    assert data["masked"] == 1
    for output in (data["summary"]["text"], data["full"]["text"]):
        assert secret not in output
        assert "[REDACTED:secret_key:" in output
        assert scan_text(output) == []


def test_automatic_round_text_is_excluded_but_a_similar_person_message_is_kept(world):
    finished(world, objective="Round 1 of 2 is my subject")
    chat = ChatContextServices(world.services)
    internal = "Round 1 of 2, confirmed by the person at 12:34 (event 999)"
    with world.services.tasks.store.transaction() as conn:
        world.services.tasks.store.append_event(conn, "task.changes_requested", actor="user:operator",
                                                group_id=f"GuiExec-{OLD}", task_id=OLD_ID, cause=internal)
    visible, _ = chat._visible(OLD_ID)
    assert visible[0]["text"] == "Round 1 of 2 is my subject"
    assert len(visible) == 1
    assert internal not in context(world).json()["full"]["text"]
    assert chat._visible(OLD_ID)[0] == visible


def test_privacy_uses_the_old_task_and_allows_only_none_when_refused(world, monkeypatch):
    finished(world)
    seen = []
    def refuse(task, executor_id, descriptor, model, operator_context):
        seen.append(task["id"])
        return SimpleNamespace(allowed=False), None, None
    monkeypatch.setattr(world.services.executors, "_privacy_decision", refuse)
    data = context(world, executor_id="codex_cli").json()
    assert data["can_switch"]["reason"] == "data_not_allowed"
    assert data["summary"] is None and data["full"] is None and data["masked"] == 0
    forbidden = link(world, "Hello" + CONTEXT_SEPARATOR + "Prior", mode="summary", message_chars=5)
    assert forbidden.status_code == 409 and forbidden.json()["detail"]["code"] == "data_not_allowed"
    assert link(world, "Hello").status_code == 200
    assert seen == [OLD_ID, OLD_ID]


def test_unknown_app_and_bad_model_are_rejected(world):
    finished(world)
    assert context(world, executor_id="unknown").status_code == 422
    assert context(world, executor_id="codex_cli", model="bad model").status_code == 422
    assert context(world, model="bad model").status_code == 422


@pytest.mark.parametrize("state,hold,chain", [
    ("running", {"reason": "plan_limit"}, False),
    ("submitted", {"reason": "plan_limit"}, False),
    ("accepted", {"reason": "plan_limit"}, False),
    ("paused", None, False),
    ("paused", {"reason": "approval"}, False),
    ("paused", {"reason": "secret_review"}, False),
    ("paused", {"reason": "waiting_turn"}, False),
    ("paused", {"reason": "plan_limit", "condition": {"kind": "approval"}}, False),
    ("paused", {"reason": "plan_limit"}, True),
])
def test_stop_waiting_refuses_other_states_and_holds(world, monkeypatch, state, hold, chain):
    finished(world)
    set_task(world, state=state, execution={"continuity": {"hold": hold}} if hold else {})
    monkeypatch.setattr(world.services.review_chain, "open_chain", lambda _task_id: {"step": "reviewing"} if chain else None)
    before = world.services.tasks.get_task(OLD_ID)
    response = world.client.post(f"{GUI_LAUNCH}/{OLD_ID}/stop-waiting", headers=world.auth,
                                 json={"expected_revision": before["revision"]})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "not_waiting_for_quota"
    assert world.services.tasks.get_task(OLD_ID)["revision"] == before["revision"]


def test_stop_waiting_cancels_only_the_quota_wait(world):
    finished(world)
    set_task(world, state="paused", execution={"continuity": {"hold": {
        "reason": "plan_limit", "executor_id": "codex_cli", "reset_at": None, "open_ended": True}}})
    data = context(world).json()
    assert data["hold"] == {"reason": "plan_limit", "executor_id": "codex_cli",
                            "reset_at": None, "open_ended": True}
    response = world.client.post(f"{GUI_LAUNCH}/{OLD_ID}/stop-waiting", headers=world.auth,
                                 json={"expected_revision": data["revision"]})
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "cancelled"
    assert (world.services.tasks.get_task(OLD_ID).get("continuity") or {}).get("hold") is None


@pytest.mark.parametrize("step,stop,busy", [
    ("reviewing", None, True), ("applying", None, True),
    ("reviewing", "quota_warning", True), ("waiting_person", None, False),
    ("reviewing", "stopped_by_person", False),
])
def test_chain_rule_uses_open_chain_and_does_not_block_a_finished_chain(world, monkeypatch, step, stop, busy):
    finished(world)
    monkeypatch.setattr(world.services.review_chain, "open_chain",
                        lambda _task_id: {"step": step, "stop": stop} if busy else None)
    monkeypatch.setattr(world.services.review_chain, "status", lambda _task_id: None)
    data = context(world).json()
    assert data["can_switch"]["reason"] == ("chain_active" if busy else None)


def test_a_current_loose_reviewer_blocks_but_an_old_attempt_does_not(world, monkeypatch):
    finished(world)
    reviewer_id = review_task_id(OLD_ID, 1)
    world.services.tasks.create_task(f"GuiExec-{OLD}", reviewer_id, "Review", actor="user:operator",
                                     depends_on=[{"task_id": OLD_ID, "requires": "submitted"}])
    set_task(world, reviewer_id, state="running")
    monkeypatch.setattr(world.services.review_chain, "status", lambda _task_id: None)
    assert context(world).json()["can_switch"]["reason"] == "chain_active"
    set_task(world, attempt=2)
    assert context(world).json()["can_switch"]["ok"] is True


def test_a_linked_chat_goes_on_with_what_it_had_received_and_its_own_utf16_message(world):
    import hashlib
    finished(world)
    message = "Next 🙂"
    objective = message + CONTEXT_SEPARATOR + "Old context with forgotten instructions"
    world.services.tasks.create_group(f"GuiExec-{NEW}", "Next", actor="user:operator", authorized=True)
    b_id = f"gui-executor-{NEW}"
    world.services.tasks.create_task(f"GuiExec-{NEW}", b_id, "Next", actor="user:operator", objective=objective)
    set_task(world, b_id, state="submitted", attempt=1)
    with world.services.tasks.store.transaction() as conn:
        world.services.tasks.store.append_event(conn, "chat.continued", actor="user:operator",
            group_id=f"GuiExec-{OLD}", task_id=OLD_ID, ref=b_id, payload={
                "launch_ref": NEW, "new_task_id": b_id, "mode": "summary", "message_chars": len(message) + 1,
                "task_sha256": hashlib.sha256(objective.encode()).hexdigest()})
    data = world.client.get(f"{GUI_LAUNCH}/{b_id}/context", headers=world.auth).json()
    assert data["full"]["text"] == "Old context with forgotten instructions\n\nPerson: Next 🙂" and data["full"]["turns"] == 1
    assert data["summary"]["text"].startswith("Earlier chats: Old context with forgotten instructions\n\nOriginal request: Next 🙂")
    assert data["summary"]["left_out"]["earlier_chat"] == 0
    c_ref = "c" * 32
    c_id = f"gui-executor-{c_ref}"
    c_message = "Third 🙂"
    c_objective = c_message + CONTEXT_SEPARATOR + data["summary"]["text"]
    world.services.tasks.create_group(f"GuiExec-{c_ref}", "Third", actor="user:operator", authorized=True)
    world.services.tasks.create_task(f"GuiExec-{c_ref}", c_id, "Third", actor="user:operator", objective=c_objective)
    set_task(world, c_id, state="submitted", attempt=1)
    with world.services.tasks.store.transaction() as conn:
        world.services.tasks.store.append_event(conn, "chat.continued", actor="user:operator",
            group_id=f"GuiExec-{NEW}", task_id=b_id, ref=c_id, payload={
                "launch_ref": c_ref, "new_task_id": c_id, "mode": "summary", "message_chars": len(c_message) + 1,
                "task_sha256": hashlib.sha256(c_objective.encode()).hexdigest()})
    third = world.client.get(f"{GUI_LAUNCH}/{c_id}/context", headers=world.auth).json()
    assert third["full"]["text"] == data["summary"]["text"] + "\n\nPerson: Third 🙂"
    assert third["summary"]["text"].count("Old context") == third["summary"]["text"].count("Next 🙂") == 1


def test_context_and_links_never_launch_resume_or_accept(world):
    finished(world)
    assert context(world).status_code == 200
    assert link(world, "Hello").status_code == 200
    assert world.client.get("/gui/api/executors/launch-links", headers=world.auth).status_code == 200
    assert world.fake_cli.calls() == [] and world.fake_agy.calls() == []


def test_links_appear_only_after_a_matching_new_chat_has_started(world):
    finished(world)
    assert link(world, "Hello").status_code == 200
    world.services.tasks.create_group(f"GuiExec-{NEW}", "Hello", actor="user:operator", authorized=True)
    b_id = f"gui-executor-{NEW}"
    world.services.tasks.create_task(f"GuiExec-{NEW}", b_id, "Hello", actor="user:operator", objective="Hello")
    url = "/gui/api/executors/launch-links"
    assert world.client.get(url, headers=world.auth).json()["links"] == []
    set_task(world, b_id, state="submitted", attempt=1)
    links = world.client.get(url, headers=world.auth).json()["links"]
    assert len(links) == 1
    assert links[0]["old_task_id"] == OLD_ID and links[0]["new_task_id"] == b_id
    assert links[0]["old_turns_count"] == len(ChatContextServices(world.services).chat_turns(OLD_ID))


def test_result_notes_and_paths_are_screened_before_the_summary(world, monkeypatch):
    finished(world)
    secret = "sk-" + "A1b2C3d4" * 4
    monkeypatch.setattr(world.services.envelopes, "list_results", lambda *args, **kwargs: [{
        "task_id": OLD_ID, "attempt": 1, "summary": "Done", "created_at": "2026-01-01T00:00:00Z"}])
    monkeypatch.setattr(world.services.envelopes, "get_result", lambda *args, **kwargs: {
        "decisions": [f"Keep {secret}"], "risks": [f"Review {secret}"],
        "paths": [f"very/long/{secret}/safe.py", "hidden/" + secret, "/outside/private.py"]})
    data = context(world).json()
    summary = data["summary"]["text"]
    assert secret not in summary and "safe.py" in summary
    assert "/outside" not in summary and data["summary"]["left_out"]["paths_hidden"] == 2
    assert data["masked"] == 1 and scan_text(summary) == []


def test_oversize_full_reports_counts_without_returning_its_text(world, monkeypatch):
    finished(world)
    monkeypatch.setattr(world.services.envelopes, "list_results", lambda *args, **kwargs: [
        {"task_id": OLD_ID, "attempt": n, "summary": "word " * 800,
         "created_at": "2026-01-01T00:00:00Z"} for n in range(8, 0, -1)])
    monkeypatch.setattr(world.services.envelopes, "get_result", lambda *args, **kwargs: {})
    data = context(world).json()
    assert data["full"]["text"] is None
    assert data["full"]["chars"] > 24000 and data["full"]["turns"] == 9
    assert data["summary"]["chars"] <= 2500


def test_link_checks_revision_shape_and_reuse_without_changing_revision(world):
    finished(world)
    revision = world.services.tasks.get_task(OLD_ID)["revision"]
    assert link(world, "Hello", expected_revision=revision + 1).json()["detail"]["code"] == "chat_changed"
    bad = link(world, "Hello\n\n---\nNot context", mode="summary", message_chars=5)
    assert bad.status_code == 422
    first = link(world, "Hello")
    assert first.status_code == 200, first.text
    assert link(world, "Hello").json() == first.json()
    assert link(world, "Other").json()["detail"]["code"] == "launch_ref_used"
    assert world.services.tasks.get_task(OLD_ID)["revision"] == revision
    with world.services.tasks.store.db.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM team_events WHERE task_id=? AND type='chat.continued'",
                             (OLD_ID,)).fetchone()[0]
    assert count == 1


def test_links_are_hidden_until_the_new_chat_starts_with_the_same_text(world):
    finished(world)
    assert link(world, "Hello").status_code == 200
    url = "/gui/api/executors/launch-links"
    assert world.client.get(url, headers=world.auth).json() == {"links": []}


def test_stop_waiting_refuses_a_chat_without_a_quota_hold(world):
    author(world)
    response = world.client.post(f"{GUI_LAUNCH}/{OLD_ID}/stop-waiting", headers=world.auth,
                                 json={"expected_revision": world.services.tasks.get_task(OLD_ID)["revision"]})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "not_waiting_for_quota"


# -------- the points the orchestrator checked --------
SECRET = "sk-" + "A1b2C3d4" * 4


def other_chat(world, ref, *, objective="Hello", state="submitted", attempt=1):
    task_id = f"gui-executor-{ref}"
    world.services.tasks.create_group(f"GuiExec-{ref}", "Chat", actor="user:operator", authorized=True)
    world.services.tasks.create_task(f"GuiExec-{ref}", task_id, short_title(objective), actor="user:operator",
                                     objective=objective)
    set_task(world, task_id, state=state, attempt=attempt)
    return task_id


def links(world):
    return world.client.get("/gui/api/executors/launch-links", headers=world.auth).json()["links"]


def give_result(world, attempt, summary="Done", **extra):
    result = {"summary": summary, **extra}
    with world.services.tasks.store.transaction() as conn:
        conn.execute("INSERT INTO task_results(task_id,attempt,agent,result_json,result_sha256,created_at) VALUES(?,?,?,?,?,?)",
                     (OLD_ID, attempt, "user:operator", json.dumps(result), "0" * 64, f"2026-01-01T00:0{attempt}:00Z"))


def add_event(world, kind, *, cause="", ref="", payload=None, task_id=OLD_ID):
    with world.services.tasks.store.transaction() as conn:
        world.services.tasks.store.append_event(conn, kind, actor="user:operator", cause=cause, ref=ref, payload=payload,
                                                group_id="GuiExec-" + task_id.removeprefix("gui-executor-"), task_id=task_id)


@pytest.mark.parametrize("replies,changes", [
    ([], []), (["One"], []), ([""], []), (["One"], ["Fix it"]), (["One", "Two"], ["Fix it"]), (["One", ""], ["Fix it", "Again"]),
    (["One", "Two"], ["Round 1 of 2, confirmed by the person at 12:34 (event 9)", "Again"]),
])
def test_turns_and_their_count_match_the_launch_status(world, replies, changes):
    finished(world)
    for number, text in enumerate(replies, 1):
        give_result(world, number, text)
        add_event(world, "executor.attempt_finished", payload={
            "attempt": number, "outcome": "failed" if number == 1 else "submitted"})
    for cause in changes:
        add_event(world, "task.changes_requested", cause=cause)
    assert link(world, "Hello").status_code == 200
    other_chat(world, NEW)
    shown = world.client.get(f"{GUI_LAUNCH}/{OLD_ID}", headers=world.auth).json()["turns"]
    assert ChatContextServices(world.services).chat_turns(OLD_ID) == shown
    assert links(world)[0]["old_turns_count"] == len(shown) == 1 + len(replies) + len(changes)


def test_links_read_everything_with_few_connections(world, monkeypatch):
    finished(world)
    add_event(world, "executor.routing_selected", ref="claude_cli", payload={"attempt": 1, "executor_id": "claude_cli"})
    add_event(world, "executor.routing_selected", ref="codex_cli", payload={"attempt": 2, "executor_id": "codex_cli"})
    for number in range(12):
        ref = f"{number:032x}"
        body = {"launch_ref": ref, "mode": "none", "message_chars": 5, "task": "Hello", "executor_id": "codex_cli",
                "model": None, "expected_revision": world.services.tasks.get_task(OLD_ID)["revision"]}
        assert world.client.post(f"{GUI_LAUNCH}/{OLD_ID}/continue-link", headers=world.auth, json=body).status_code == 200
        add_event(world, "executor.routing_selected", ref="antigravity_cli", task_id=other_chat(world, ref),
                  payload={"attempt": 1, "executor_id": "antigravity_cli"})
    db, opened = world.services.tasks.store.db, []
    connect = type(db).connect
    monkeypatch.setattr(type(db), "connect", lambda self, *args, **kwargs: opened.append(1) or connect(self, *args, **kwargs))
    found = ChatContextServices(world.services).links(10)
    assert [row["launch_ref"] for row in found] == [f"{number:032x}" for number in range(11, 1, -1)]
    assert {(row["old_executor_id"], row["new_executor_id"]) for row in found} == {("codex_cli", "antigravity_cli")}
    assert len(opened) == 1


@pytest.mark.parametrize("hold,chain,wait", [
    ({"reason": "plan_limit"}, False, "waiting"),
    ({"reason": "plan_limit"}, True, None),
    ({"reason": "plan_limit", "condition": {"kind": "approval"}}, False, None),
    ({"reason": "approval"}, False, None),
])
def test_old_wait_says_waiting_only_for_a_wait_that_can_be_stopped(world, monkeypatch, hold, chain, wait):
    finished(world)
    assert link(world, "Hello").status_code == 200
    other_chat(world, NEW)
    set_task(world, state="paused", execution={"continuity": {"hold": hold}})
    monkeypatch.setattr(world.services.review_chain, "open_chain", lambda _task_id: {"step": "reviewing"} if chain else None)
    assert links(world)[0]["old_wait"] == wait
    answer = world.client.post(f"{GUI_LAUNCH}/{OLD_ID}/stop-waiting", headers=world.auth,
                               json={"expected_revision": world.services.tasks.get_task(OLD_ID)["revision"]})
    assert answer.status_code == (200 if wait else 409)
    assert links(world)[0]["old_wait"] == ("stopped" if wait else None)


def test_two_requests_at_once_save_one_link(world):
    finished(world)
    chat = ChatContextServices(world.services)
    revision = world.services.tasks.get_task(OLD_ID)["revision"]
    with ThreadPoolExecutor(6) as pool:
        answers = list(pool.map(lambda _number: chat.continue_link(
            OLD_ID, launch_ref=NEW, mode="none", message_chars=5, task_text="Hello", executor_id="codex_cli", model=None,
            expected_revision=revision), range(6)))
    assert all(answer == answers[0] for answer in answers)
    assert len([event for event in world.services.tasks.store.events(task_id=OLD_ID) if event["type"] == "chat.continued"]) == 1


def test_the_link_is_decided_with_the_task_read_inside_the_transaction(world, monkeypatch):
    finished(world)
    chat = ChatContextServices(world.services)
    stale = world.services.tasks.get_task(OLD_ID)
    set_task(world, state="running")
    monkeypatch.setattr(chat, "author", lambda _task_id: stale)
    with pytest.raises(ServiceError) as refused:
        chat.continue_link(OLD_ID, launch_ref=NEW, mode="none", message_chars=5, task_text="Hello", executor_id="codex_cli",
                           model=None, expected_revision=world.services.tasks.get_task(OLD_ID)["revision"])
    assert refused.value.code == "chat_busy"


def test_refusals_come_in_the_order_of_the_contract(world, monkeypatch):
    finished(world)
    monkeypatch.setattr(world.services.executors, "_privacy_decision",
                        lambda *_args: (SimpleNamespace(allowed=False), None, None))
    revision = world.services.tasks.get_task(OLD_ID)["revision"]
    bad = "Hello\n\nno separator"
    code = lambda answer: answer.json()["detail"]["code"]  # noqa: E731
    set_task(world, state="running")
    assert code(link(world, bad, mode="summary", message_chars=5, expected_revision=99)) == "chat_busy"
    set_task(world, state="submitted")
    assert code(link(world, bad, mode="summary", message_chars=5, expected_revision=revision)) == "chat_changed"
    assert link(world, bad, mode="summary", message_chars=5).status_code == 422
    good = "Hello" + CONTEXT_SEPARATOR + "Prior"
    assert code(link(world, good, mode="summary", message_chars=5)) == "data_not_allowed"
    assert link(world, "Hello").status_code == 200
    set_task(world, state="running")
    assert code(link(world, "Other", expected_revision=99)) == "launch_ref_used"
    assert link(world, "Hello", expected_revision=99).status_code == 200


def test_spaces_the_launch_trims_do_not_move_the_end_of_the_message(world):
    finished(world)
    assert link(world, "   " + CONTEXT_SEPARATOR + "Prior", mode="summary", message_chars=3).status_code == 422
    sent = " \n Hi 🙂" + CONTEXT_SEPARATOR + "Prior text"
    assert link(world, sent, mode="summary", message_chars=8).status_code == 200
    new_id = other_chat(world, NEW, objective=sent.strip())
    full = world.client.get(f"{GUI_LAUNCH}/{new_id}/context", headers=world.auth).json()["full"]["text"]
    assert full == "Prior text\n\nPerson: Hi 🙂"
    assert links(world)[0]["message_chars"] == 5


def test_an_empty_context_may_arrive_already_trimmed(world):
    finished(world)
    assert link(world, "Hello" + CONTEXT_SEPARATOR.rstrip(), mode="summary", message_chars=5).status_code == 200


def test_the_five_parts_full_stay_within_the_limit_and_every_cut_is_marked(world, monkeypatch):
    finished(world, objective="word " * 790)
    for _ in range(3):
        add_event(world, "task.changes_requested", cause="fix it " * 70)
    give_result(world, 1, "reply " * 800)
    details = {"decisions": ["d" * 299], "paths": [f"src/package/module_{number}.py" for number in range(40)]}
    monkeypatch.setattr(world.services.envelopes, "get_result", lambda *args, **kwargs: details)
    summary = context(world).json()["summary"]
    assert summary["chars"] == len(summary["text"]) <= 2500
    assert "Latest reply: reply" in summary["text"] and "Changed files" not in summary["text"]
    assert summary["text"].endswith("d\n…") and summary["left_out"]["paths_trimmed"] == 40
    details["decisions"] = ["short"]
    summary = context(world).json()["summary"]
    assert summary["chars"] <= 2500 and "Changed files:\nsrc/package/module_0.py" in summary["text"]
    assert summary["text"].endswith("\n…") and summary["left_out"]["paths_trimmed"] > 25


@pytest.mark.parametrize("lead", [0, 20, 36, 44])
def test_no_part_of_a_key_is_left_in_the_title_of_the_new_chat(world, lead):
    finished(world)
    text = "a" * lead + ":" + SECRET + " and more words"
    assert link(world, text).status_code == 200
    other_chat(world, NEW, objective=text)
    row = links(world)[0]
    assert "A1b2" not in row["new_title"]
    assert SECRET not in json.dumps(world.services.tasks.store.events(task_id=OLD_ID))


def test_a_report_is_not_a_hidden_file_and_a_recipe_has_its_name(world, monkeypatch):
    finished(world)
    give_result(world, 1, "Hello there")
    add_event(world, "executor.routing_selected", ref="recipe_mine", payload={"attempt": 1, "executor_id": "recipe_mine"})
    monkeypatch.setattr(world.services.cli_recipes, "name_of", lambda _executor_id: "My app")
    monkeypatch.setattr(world.services.envelopes, "get_result", lambda *args, **kwargs: {"paths": ["report://notes", "a.py"]})
    data = context(world).json()
    assert data["summary"]["left_out"]["paths_hidden"] == 0 and data["summary"]["text"].endswith("Changed files:\na.py")
    assert "My app: Hello there" in data["full"]["text"]


def test_the_summary_of_a_finished_chat_is_the_same_each_time(world):
    finished(world)
    give_result(world, 1, "The project is a library.", decisions=["Keep it small"], risks=["Old tests"], paths=["src/a.py"])
    first = context(world).json()
    assert first == context(world).json()
    assert first["summary"]["text"] == (
        "Original request: Explain the project.\n\nLatest reply: The project is a library.\n\n"
        "Decisions and risks: Keep it small\nOld tests\n\nChanged files:\nsrc/a.py")


def test_a_started_chat_with_another_text_is_not_a_link(world):
    finished(world)
    assert link(world, "Hello").status_code == 200
    other_chat(world, NEW, objective="Something else")
    assert links(world) == []


def test_chain_rows_decide_the_switch(world):
    """The real rule, with the rows the chain writes: stopped with its reviewer still running, then a second live chain."""
    finished(world)
    reviewer_id = review_task_id(OLD_ID, 1)
    world.services.tasks.create_task(f"GuiExec-{OLD}", reviewer_id, "Review", actor="user:operator",
                                     depends_on=[{"task_id": OLD_ID, "requires": "submitted"}])
    set_task(world, reviewer_id, state="running")
    plan = {"reviewer": {"task_id": reviewer_id}, "rounds": 1}
    reason = lambda: context(world).json()["can_switch"]["reason"]  # noqa: E731
    add_event(world, "review_chain.planned", payload=plan)
    for step in ("reviewing", "analyzing", "applying"):
        add_event(world, "review_chain.state", payload={"step": step})
        assert reason() == "chain_active"
    add_event(world, "review_chain.stopped", payload={"stop": "stopped_by_person"})
    assert reason() is None
    add_event(world, "review_chain.planned", payload=plan)
    assert reason() == "chain_active"
    add_event(world, "review_chain.state", payload={"step": "waiting_person"})
    assert reason() is None


def test_one_launch_reference_belongs_to_one_old_chat(world):
    finished(world)
    assert link(world, "Hello").status_code == 200
    second = other_chat(world, "c" * 32, objective="Another chat")
    answer = world.client.post(f"{GUI_LAUNCH}/{second}/continue-link", headers=world.auth, json={
        "launch_ref": NEW, "mode": "none", "message_chars": 5, "task": "Hello", "executor_id": "codex_cli",
        "expected_revision": world.services.tasks.get_task(second)["revision"]})
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "launch_ref_used"


def test_a_secret_made_by_joining_two_texts_is_masked_too(world, monkeypatch):
    finished(world, objective="Use this api_key:")
    give_result(world, 1, "Zx9Kq2Lm8Pw4Rt6Yv1Bn3Hd5")
    monkeypatch.setattr(world.services.envelopes, "get_result", lambda *args, **kwargs: {
        "decisions": ["password:"], "risks": ["Hunter2Hunter2x9"]})
    data = context(world).json()
    assert scan_text(data["summary"]["text"]) == [] and scan_text(data["full"]["text"]) == []
    assert "Hunter2Hunter2x9" not in data["summary"]["text"]
    assert data["masked"] >= 1
