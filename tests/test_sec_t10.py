# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T10: an approved launch click that nobody spent expires 120 s after the person's decision.

The browser approves the click of a launch and its second POST may never arrive (a closed tab, a lost network). That
approval can start something only inside the window of the challenge, counted from the decision that the event log keeps.
The clocks are injected (``UserApprovalServices.clock`` and ``.monotonic``): nothing here sleeps. The apps are fakes."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from launch_click_helpers import approve_click, click_request
from multiagent.db import database
from multiagent.gui.security import APPROVAL_WINDOW_SECONDS
from multiagent.services.user_approvals import UserApprovalServices
from test_gui_executor_launch import GUI_LAUNCH, launch_body
from test_orq_t71b import all_task_ids, make_author, review_body, world  # noqa: F401  (a fixture)
from test_orq_t72a import wait_chain
from test_orq_t73a_backend import LAUNCH_FLOOR, agy, chain_to_warning  # noqa: F401  (a fixture)

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
EXPIRED = "invalid_or_expired_code"           # the cause ``text.js`` shows as "The approval took too long. Approve again."


def post(world, path, body):
    return world.client.post(path, headers=world.auth, json=body)


def ask_click(world, path, body) -> str:
    """The first POST of the chat and the person's approval; the second POST is the test's."""
    response = post(world, path, body)
    details = click_request(response)
    assert details is not None, response.text
    return approve_click(world.services, details)


def cause_of(response) -> str:
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_state" and detail["details"]["reason"] == "user_click_required", detail
    return detail["details"]["cause"]


def approval_events(world, approval_id) -> list[dict]:
    return [event for event in world.services.tasks.store.events(limit=5000) if event["ref"] == approval_id]


def decided_at(world, approval_id) -> datetime:
    return next(datetime.fromisoformat(event["created_at"]) for event in approval_events(world, approval_id)
                if event["type"] == "user_approval.decided")


def set_age(world, approval_id, seconds: float) -> None:
    """Both clocks say that ``seconds`` have passed since the decision."""
    approvals = world.services.user_approvals
    moment = decided_at(world, approval_id) + timedelta(seconds=seconds)
    approvals.clock = lambda: moment
    known = getattr(approvals, "_decided_monotonic", {}).get(approval_id)
    if known is not None:
        approvals.monotonic = lambda: known + seconds


def set_decision_stamp(world, approval_id, stamp: str) -> None:
    with world.services.tasks.store.transaction() as conn:
        conn.execute("UPDATE team_events SET created_at=? WHERE ref=? AND type='user_approval.decided'",
                     (stamp, approval_id))


def recreate(world, monkeypatch) -> None:
    """A new service over the same database, as after a restart: it knows only what the rows say."""
    monkeypatch.setattr(world.services, "user_approvals", UserApprovalServices(world.services))


def effects(world, author: str = "") -> dict:
    """What a launch would change: tasks with their attempts, groups, the chain's plan and the calls to the apps."""
    with world.services.tasks.store.db.connect() as conn:
        groups = [row["id"] for row in conn.execute("SELECT id FROM task_groups ORDER BY id")]
    tasks = {task_id: (task["state"], task["attempt"], task["revision"])
             for task_id in all_task_ids(world) for task in [world.services.tasks.get_task(task_id)]}
    return {"tasks": tasks, "groups": groups, "calls": len(world.fake_cli.calls()),
            "chain": world.services.review_chain.status(author) if author else None}


# Each operation of the launch click: its path, its body and the author whose chain it may touch.
def _new(world):
    return GUI_LAUNCH, launch_body("claude_cli", launch_ref="a" * 32), ""


def _resume(world):
    author = make_author(world)
    return GUI_LAUNCH, launch_body("codex_cli", model="gpt-6.1-sol", task="Go on.", follow_up_of=author), author


def _new_session(world):
    author = make_author(world)
    world.services.tasks.transition(author, "request_changes", actor="user:operator", cause="Redo this part.")
    return GUI_LAUNCH, launch_body("codex_cli", model="gpt-6.1-sol", task="Redo this part.", follow_up_of=author,
                                   follow_up_mode="new_session"), author


def _review(world):
    author = make_author(world)
    return f"{GUI_LAUNCH}/{author}/review", review_body(), author


def _chain(world):
    author = make_author(world)
    return f"{GUI_LAUNCH}/{author}/review", review_body(analyze=True, rounds=1), author


OPERATIONS = {"new": _new, "follow_up_resume": _resume, "follow_up_new_session": _new_session, "review": _review,
              "review_chain": _chain}


def test_the_window_is_the_one_of_the_challenge():
    assert APPROVAL_WINDOW_SECONDS == 120


@pytest.mark.parametrize("recreated", [False, True], ids=["same_service", "recreated_service"])
@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_click_older_than_the_window_starts_nothing(world, monkeypatch, operation, recreated):
    path, body, author = OPERATIONS[operation](world)
    approval_id = ask_click(world, path, body)
    if recreated:
        recreate(world, monkeypatch)
    set_age(world, approval_id, 121)
    before = effects(world, author)
    assert cause_of(post(world, path, {**body, "approval_id": approval_id})) == EXPIRED
    assert effects(world, author) == before


@pytest.mark.parametrize("recreated", [False, True], ids=["same_service", "recreated_service"])
@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_click_inside_the_window_works_once(world, monkeypatch, operation, recreated):
    path, body, author = OPERATIONS[operation](world)
    approval_id = ask_click(world, path, body)
    if recreated:
        recreate(world, monkeypatch)
    set_age(world, approval_id, 119)
    calls = len(world.fake_cli.calls())
    response = post(world, path, {**body, "approval_id": approval_id})
    wait_chain()
    assert response.status_code in (200, 202), response.text
    assert len(world.fake_cli.calls()) > calls
    assert world.services.user_approvals.peek(approval_id)["state"] == "consumed"
    item = world.services.user_approvals.peek(approval_id)
    assert not world.services.user_approvals.consume(approval_id, sha256=item["sha256"], destination=item["destination"])


def test_the_click_that_goes_on_after_a_quota_warning_expires_too(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", LAUNCH_FLOOR)
    path, body = f"{GUI_LAUNCH}/{author}/chain/continue", {"confirmed": True}
    late = ask_click(world, path, body)
    set_age(world, late, 121)
    before, launched = effects(world, author), len(script.calls)
    assert cause_of(post(world, path, {**body, "approval_id": late})) == EXPIRED
    assert effects(world, author) == before and len(script.calls) == launched
    assert chain.status(author)["stop"] == "quota_warning"           # it still waits for the person
    again = ask_click(world, path, body)
    assert again != late
    set_age(world, again, 119)
    assert post(world, path, {**body, "approval_id": again}).status_code == 202
    wait_chain()
    assert len(script.calls) > launched


@pytest.mark.parametrize("seconds, works", [(0, True), (119.999, True), (120, False), (86400, False)])
def test_the_edge_of_the_window(world, seconds, works):
    path, body, _ = _new(world)
    approval_id = ask_click(world, path, body)
    set_age(world, approval_id, seconds)
    response = post(world, path, {**body, "approval_id": approval_id})
    assert (response.status_code in (200, 202)) is works, response.text
    assert bool(world.fake_cli.calls()) is works


def test_an_old_decision_in_the_database_is_refused_with_the_real_clock(world, monkeypatch):
    path, body, _ = _new(world)
    approval_id = ask_click(world, path, body)
    set_decision_stamp(world, approval_id, "2026-01-01T00:00:00+00:00")
    recreate(world, monkeypatch)
    assert cause_of(post(world, path, {**body, "approval_id": approval_id})) == EXPIRED
    assert all_task_ids(world) == [] and world.fake_cli.calls() == []


@pytest.mark.parametrize("stamp", ["", "yesterday", "2026-13-45T99:00:00+00:00", "NAIVE"])
def test_a_decision_without_a_readable_time_is_refused(world, stamp):
    path, body, _ = _new(world)
    approval_id = ask_click(world, path, body)
    naive = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    set_decision_stamp(world, approval_id, naive if stamp == "NAIVE" else stamp)
    assert cause_of(post(world, path, {**body, "approval_id": approval_id})) == EXPIRED
    assert all_task_ids(world) == [] and world.fake_cli.calls() == []


def test_a_wall_clock_that_goes_back_does_not_make_the_click_live_longer(world):
    path, body, _ = _new(world)
    approval_id = ask_click(world, path, body)
    approvals = world.services.user_approvals
    set_age(world, approval_id, 300)                                  # 300 s really passed…
    moment = decided_at(world, approval_id) + timedelta(seconds=30)
    approvals.clock = lambda: moment                                  # …but the wall clock was set back
    assert cause_of(post(world, path, {**body, "approval_id": approval_id})) == EXPIRED
    assert all_task_ids(world) == [] and world.fake_cli.calls() == []


def set_clock_back(monkeypatch, hours: float = 1) -> None:
    """The computer corrected its clock backwards while the GUI is open: the last stamp is ahead of the clock, and
    ``utcnow`` keeps every new stamp after it (one microsecond each) until the clock catches up."""
    monkeypatch.setattr(database, "_LAST_UTCNOW", datetime.now(timezone.utc) + timedelta(hours=hours))


def test_a_clock_corrected_backwards_does_not_stop_the_launches(world, monkeypatch):
    path, body, _ = _new(world)
    set_clock_back(monkeypatch)
    approval_id = ask_click(world, path, body)
    assert decided_at(world, approval_id) > datetime.now(timezone.utc) + timedelta(minutes=50)
    response = post(world, path, {**body, "approval_id": approval_id})
    assert response.status_code in (200, 202), response.text
    assert len(world.fake_cli.calls()) == 1


def test_a_clock_corrected_backwards_does_not_lengthen_the_window(world, monkeypatch):
    path, body, _ = _new(world)
    set_clock_back(monkeypatch)
    approvals = world.services.user_approvals
    monkeypatch.setattr(approvals, "monotonic", lambda: 1000.0)       # round: a real reading plus 120 may round to less
    approval_id = ask_click(world, path, body)
    monkeypatch.setattr(approvals, "monotonic", lambda: 1120.0)
    assert cause_of(post(world, path, {**body, "approval_id": approval_id})) == EXPIRED
    assert all_task_ids(world) == [] and world.fake_cli.calls() == []


def test_after_a_restart_a_decision_ahead_of_the_clock_is_refused_and_the_next_click_works(world, monkeypatch):
    path, body, _ = _new(world)
    set_clock_back(monkeypatch)
    lost = ask_click(world, path, body)
    recreate(world, monkeypatch)                                      # only the stored time is left, and it is ahead
    assert cause_of(post(world, path, {**body, "approval_id": lost})) == EXPIRED
    assert all_task_ids(world) == [] and world.fake_cli.calls() == []
    again = ask_click(world, path, body)
    assert again != lost
    assert post(world, path, {**body, "approval_id": again}).status_code in (200, 202)
    assert len(world.fake_cli.calls()) == 1


@pytest.mark.parametrize("recreated", [False, True], ids=["same_service", "recreated_service"])
def test_an_expired_click_is_never_valid_again(world, monkeypatch, recreated):
    path, body, _ = _new(world)
    approval_id = ask_click(world, path, body)
    set_age(world, approval_id, 121)
    assert cause_of(post(world, path, {**body, "approval_id": approval_id})) == EXPIRED
    if recreated:
        recreate(world, monkeypatch)
    set_age(world, approval_id, 10)                                   # the clock goes back into the window
    assert cause_of(post(world, path, {**body, "approval_id": approval_id})) == "approval_not_valid"
    approvals = world.services.user_approvals
    item = approvals.peek(approval_id)
    assert item["state"] == "consumed"
    assert not approvals.consume(approval_id, sha256=item["sha256"], destination=item["destination"])
    with pytest.raises(Exception, match="no longer valid"):
        approvals.decide(approval_id, "approve")                      # nobody can approve it a second time
    closed = [event for event in approval_events(world, approval_id) if event["type"] == "user_approval.consumed"]
    assert [event["payload"] for event in closed] == [{"expired": True}]
    assert all_task_ids(world) == [] and world.fake_cli.calls() == []


def test_the_chat_can_ask_for_the_click_again_after_it_expired(world):
    path, body, _ = _new(world)
    late = ask_click(world, path, body)
    set_age(world, late, 121)
    assert cause_of(post(world, path, {**body, "approval_id": late})) == EXPIRED
    again = ask_click(world, path, body)
    assert again != late
    set_age(world, again, 1)
    assert post(world, path, {**body, "approval_id": again}).status_code in (200, 202)
    assert len(world.fake_cli.calls()) == 1


def test_an_unspent_expired_click_is_not_offered_to_the_next_send(world):
    path, body, _ = _new(world)
    lost = ask_click(world, path, body)                               # the second POST never arrived
    set_age(world, lost, 121)
    details = click_request(post(world, path, body))                  # the person sends the same text again
    assert details is not None and details["approval_id"] != lost
    assert all_task_ids(world) == [] and world.fake_cli.calls() == []


def test_a_late_click_for_another_request_is_refused_and_not_spent(world):
    path, body, _ = _new(world)
    approval_id = ask_click(world, path, body)
    set_age(world, approval_id, 121)
    changed = {**body, "task": "Another text.", "approval_id": approval_id}
    assert cause_of(post(world, path, changed)) == "approval_not_valid"
    assert all_task_ids(world) == [] and world.fake_cli.calls() == []


def test_the_other_approvals_keep_no_expiry(world):
    approvals, digest = world.services.user_approvals, "b" * 64
    for kind in ("secret_send", "memory_delete", "folder_write"):
        asked = approvals.request(kind=kind, destination={"to": kind}, location={"source": "test"}, sha256=digest)
        approvals.decide(asked["id"], "approve")
        set_age(world, asked["id"], 86400)
        assert approvals.peek(asked["id"])["state"] == "approved"
        assert approvals.consume(asked["id"], sha256=digest, destination={"to": kind})


@needs_node
def test_the_browser_keeps_the_draft_and_says_that_the_approval_took_too_long():
    root = Path(__file__).resolve().parents[1] / "multiagent/gui/static/js"
    script = f"""
      import {{ launchWithClick }} from {json.dumps((root / "launch-click.js").as_uri())};
      import {{ ApiError }} from {json.dumps((root / "api.js").as_uri())};
      import {{ errorText }} from {json.dumps((root / "text.js").as_uri())};
      const calls = [];
      const refuse = (cause, more) => new ApiError({{ status: 409, code: 'invalid_state',
        details: {{ reason: 'user_click_required', cause, ...more }} }});
      const post = async (path, token, body) => {{
        calls.push(path);
        if (path.endsWith('/challenge')) return {{ code: 'code', sha256: 'digest' }};
        if (path.endsWith('/decision')) return {{ state: 'approved' }};
        throw body.approval_id ? refuse({json.dumps(EXPIRED)})
          : refuse('executor_launch_click', {{ approval_id: 'ap1', sha256: 'digest' }});
      }};
      try {{ await launchWithClick('/launch', 'token', {{ confirmed: true }}, post); }}
      catch (error) {{ console.log(JSON.stringify({{ calls, details: error.details, text: errorText(error) }})); }}
    """
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                          encoding="utf-8", timeout=15, check=False)
    assert done.returncode == 0, done.stderr
    caught = json.loads(done.stdout)
    assert caught["calls"].count("/launch") == 2                      # the challenge is not asked again on its own
    assert caught["details"]["reason"] == "user_click_required"       # new-session.js keeps the draft for this reason
    assert caught["text"] in ("The approval took too long. Approve again.",
                              "La aprobación tardó demasiado. Vuelve a aprobar.")
