"""SEC-T09: a GUI executor launch needs one browser click for its exact request."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
from threading import Barrier

import pytest

from multiagent.services import ServiceError
from test_gui_executor_launch import GUI_LAUNCH, allow_write, launch_body, register_folder, world

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
CHAIN = {"confirmed": True, "executor_id": "codex_cli", "model": "gpt-6.1-sol", "analyze": True, "rounds": 1}


def _post(world, body, path=GUI_LAUNCH):
    return world.client.post(path, headers=world.auth, json=body)


def _ask(world, body, path=GUI_LAUNCH):
    reply = _post(world, body, path)
    assert reply.status_code == 409, reply.text
    details = reply.json()["detail"]["details"]
    assert details["reason"] == "user_click_required"
    assert details["cause"] == "executor_launch_click"
    assert len(details["sha256"]) == 64
    return details


def _click(world, details):
    world.services.user_approvals.decide(details["approval_id"], "approve")
    return details["approval_id"]


def _assert_invalid_click(response, cause="approval_not_valid"):
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_state", detail
    assert detail["details"]["reason"] == "user_click_required", detail
    assert detail["details"]["cause"] == cause, detail


def test_token_and_confirmation_create_nothing_without_click(world):
    world.configure(("claude_cli",))
    body = launch_body("claude_cli", launch_ref="a" * 32)
    _ask(world, body)
    assert world.services.tasks.list_tasks() == []
    assert world.fake_cli.calls() == []


def test_click_names_exact_body_and_is_spent_once(world):
    world.configure(("claude_cli",))
    body = launch_body("claude_cli", launch_ref="b" * 32)
    approval = _click(world, _ask(world, body))
    changed = _post(world, {**body, "task": "Different text", "approval_id": approval})
    _assert_invalid_click(changed)
    assert world.services.tasks.list_tasks() == [] and world.fake_cli.calls() == []
    launched = _post(world, {**body, "approval_id": approval})
    assert launched.status_code in (200, 202), launched.text
    assert _post(world, {**body, "approval_id": approval}).status_code == 409
    assert len(world.fake_cli.calls()) == 1


def test_two_posts_with_one_click_make_one_task(world):
    world.configure(("claude_cli",))
    body = launch_body("claude_cli", launch_ref="c" * 32)
    approval = _click(world, _ask(world, body))
    barrier = Barrier(3)

    def send():
        barrier.wait()
        return _post(world, {**body, "approval_id": approval})

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(send)
        second = pool.submit(send)
        barrier.wait()
        replies = (first.result(), second.result())
    assert sorted(reply.status_code in (200, 202) for reply in replies) == [False, True]
    assert len(world.fake_cli.calls()) == 1
    assert [task["id"] for task in world.services.tasks.list_tasks()] == ["gui-executor-" + "c" * 32]
    assert world.services.user_approvals.peek(approval)["state"] == "consumed"


def test_manual_follow_up_needs_another_click(world):
    world.configure(("claude_cli",))
    first = launch_body("claude_cli", launch_ref="d" * 32)
    first_id = _click(world, _ask(world, first))
    task_id = _post(world, {**first, "approval_id": first_id}).json()["task_id"]
    before = len(world.fake_cli.calls())
    follow = launch_body("claude_cli", task="Continue the summary.", follow_up_of=task_id)
    asked = _ask(world, follow)
    assert len(world.fake_cli.calls()) == before
    assert world.services.tasks.get_task(task_id)["state"] == "submitted"
    approved = _click(world, asked)
    sent = _post(world, {**follow, "approval_id": approved})
    assert sent.status_code in (200, 202), sent.text
    assert len(world.fake_cli.calls()) == before + 1


def test_review_chain_needs_one_click_before_plan_or_reviewer(world):
    world.configure(("claude_cli", "codex_cli"))
    first = launch_body("claude_cli", launch_ref="e" * 32)
    task_id = _post(world, {**first, "approval_id": _click(world, _ask(world, first))}).json()["task_id"]
    before = len(world.fake_cli.calls())
    path = f"{GUI_LAUNCH}/{task_id}/review"
    review = {"confirmed": True, "executor_id": "codex_cli", "model": "gpt-6.1-sol",
              "analyze": True, "rounds": 1}
    asked = _ask(world, review, path)
    assert len(world.fake_cli.calls()) == before
    assert world.services.review_chain.status(task_id) is None
    approved = _click(world, asked)
    launched = _post(world, {**review, "approval_id": approved}, path)
    assert launched.status_code in (200, 202), launched.text
    assert world.services.review_chain.status(task_id) is not None
    assert _post(world, {**review, "approval_id": approved}, path).json()["created"] is False


def test_browser_session_is_needed_for_challenge(world):
    world.configure(("claude_cli",))
    asked = _ask(world, launch_body("claude_cli", launch_ref="f" * 32))
    path = f"/gui/api/approvals/{asked['approval_id']}/challenge"
    assert _post(world, {}, path).status_code in (401, 403, 409)
    world.client.app.state.approval_sessions.bootstrap_code = "123456"
    session = _post(world, {"code": "123456"}, "/gui/api/approvals/session")
    assert session.status_code == 200, session.text
    challenge = _post(world, {}, path)
    assert challenge.status_code == 200 and challenge.json()["sha256"] == asked["sha256"]
    decision = _post(world, {"code": challenge.json()["code"], "decision": "approve"},
                     f"/gui/api/approvals/{asked['approval_id']}/decision")
    assert decision.status_code == 200 and decision.json()["state"] == "approved"


@needs_node
def test_browser_helper_challenges_and_retries_only_the_original_body():
    module = (Path(__file__).resolve().parents[1] / "multiagent/gui/static/js/launch-click.js").as_uri()
    script = f"""
      import {{ launchWithClick }} from {json.dumps(module)};
      import {{ ApiError }} from {json.dumps((Path(__file__).resolve().parents[1] / 'multiagent/gui/static/js/api.js').as_uri())};
      const calls = [];
      const original = {{ confirmed: true, task: 'Original', executor_id: 'claude_cli' }};
      let count = 0;
      const post = async (path, token, body) => {{
        calls.push([path, body]);
        if (path === '/launch' && ++count === 1)
          throw new ApiError({{ status: 409, code: 'invalid_state', details: {{ reason: 'user_click_required',
            cause: 'executor_launch_click', approval_id: 'ap1', sha256: 'digest' }} }});
        if (path.endsWith('/challenge')) {{ original.task = 'Changed'; return {{ code: 'code', sha256: 'digest' }}; }}
        if (path.endsWith('/decision')) return {{ state: 'approved' }};
        return {{ ok: true }};
      }};
      await launchWithClick('/launch', 'token', original, post);
      console.log(JSON.stringify(calls));
    """
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                          timeout=15, check=False)
    assert done.returncode == 0, done.stderr
    calls = json.loads(done.stdout)
    assert [path for path, _ in calls] == ["/launch", "/gui/api/approvals/ap1/challenge",
                                           "/gui/api/approvals/ap1/decision", "/launch"]
    assert calls[-1][1]["task"] == "Original" and calls[-1][1]["approval_id"] == "ap1"


@pytest.mark.parametrize("changed", [
    {"task": "Different text"}, {"executor_id": "codex_cli"}, {"model": "model-x"},
    {"effort": "high"}, {"accept_quota_warning": True}, {"launch_ref": "2" * 32},
])
def test_approved_click_cannot_change_launch_selection(world, changed):
    world.configure(("claude_cli", "codex_cli"))
    body = launch_body("claude_cli", launch_ref="1" * 32)
    asked = _ask(world, body)
    approval = _click(world, asked)
    changed_reply = _post(world, {**body, **changed, "approval_id": approval})
    _assert_invalid_click(changed_reply)
    assert world.services.tasks.list_tasks() == [] and world.fake_cli.calls() == []
    assert world.services.user_approvals.peek(approval)["state"] == "approved"


def test_approval_events_hide_task_text_and_do_not_show_in_pending(world):
    world.configure(("claude_cli",))
    secret_text = "Synthetic task with private content 987654"
    asked = _ask(world, launch_body("claude_cli", task=secret_text))
    assert world.services.user_approvals.pending() == []
    events = [event for event in world.services.tasks.store.events(limit=500)
              if event["ref"] == asked["approval_id"]]
    assert len(events) == 1 and secret_text not in str(events[0])
    assert events[0]["payload"]["sha256"] == asked["sha256"]


def test_new_session_follow_up_needs_its_own_click(world):
    world.configure(("claude_cli",))
    first = launch_body("claude_cli", launch_ref="3" * 32)
    task_id = _post(world, {**first, "approval_id": _click(world, _ask(world, first))}).json()["task_id"]
    world.services.tasks.transition(task_id, "request_changes", actor="user:operator", cause="Redo this part.")
    before = len(world.fake_cli.calls())
    body = launch_body("claude_cli", task="Redo this part.", follow_up_of=task_id,
                       follow_up_mode="new_session")
    asked = _ask(world, body)
    assert len(world.fake_cli.calls()) == before
    result = _post(world, {**body, "approval_id": _click(world, asked)})
    assert result.status_code in (200, 202), result.text
    assert len(world.fake_cli.calls()) == before + 1


@pytest.mark.parametrize("changed", [{"analyze": False, "rounds": 0}, {"rounds": 2}])
def test_review_click_cannot_change_chain_plan(world, changed):
    world.configure(("claude_cli", "codex_cli"))
    first = launch_body("claude_cli", launch_ref="4" * 32)
    task_id = _post(world, {**first, "approval_id": _click(world, _ask(world, first))}).json()["task_id"]
    body = {"confirmed": True, "executor_id": "codex_cli", "model": "gpt-6.1-sol",
            "analyze": True, "rounds": 1}
    path = f"{GUI_LAUNCH}/{task_id}/review"
    approval = _click(world, _ask(world, body, path))
    before = len(world.fake_cli.calls())
    refused = _post(world, {**body, **changed, "approval_id": approval}, path)
    _assert_invalid_click(refused)
    assert len(world.fake_cli.calls()) == before
    assert world.services.review_chain.status(task_id) is None
    assert world.services.tasks.list_tasks() == [world.services.tasks.get_task(task_id)]


def test_plain_review_needs_click_without_creating_chain_plan(world):
    world.configure(("claude_cli", "codex_cli"))
    first = launch_body("claude_cli", launch_ref="5" * 32)
    task_id = _post(world, {**first, "approval_id": _click(world, _ask(world, first))}).json()["task_id"]
    body = {"confirmed": True, "executor_id": "codex_cli", "model": "gpt-6.1-sol"}
    path = f"{GUI_LAUNCH}/{task_id}/review"
    asked = _ask(world, body, path)
    result = _post(world, {**body, "approval_id": _click(world, asked)}, path)
    assert result.status_code in (200, 202), result.text
    assert world.services.review_chain.status(task_id) is None


def test_rejected_click_starts_nothing(world):
    world.configure(("claude_cli",))
    body = launch_body("claude_cli", launch_ref="6" * 32)
    asked = _ask(world, body)
    world.services.user_approvals.decide(asked["approval_id"], "reject")
    refused = _post(world, {**body, "approval_id": asked["approval_id"]})
    assert refused.status_code == 409
    assert world.services.tasks.list_tasks() == [] and world.fake_cli.calls() == []


def test_approval_by_another_actor_cannot_launch(world):
    world.configure(("claude_cli",))
    body = launch_body("claude_cli", launch_ref="0" * 32)
    approval = _ask(world, body)["approval_id"]
    world.services.user_approvals.decide(approval, "approve", actor="user:operator")
    assert world.services.user_approvals.decided_by(approval) == "user:operator"

    refused = _post(world, {**body, "approval_id": approval})
    _assert_invalid_click(refused)
    assert world.services.tasks.list_tasks() == [] and world.fake_cli.calls() == []
    assert world.services.user_approvals.peek(approval)["state"] == "approved"


def test_failure_after_consumption_needs_another_click(world, monkeypatch):
    world.configure(("claude_cli",))
    body = launch_body("claude_cli")
    approval = _click(world, _ask(world, body))

    def fail(*args, **kwargs):
        raise ServiceError("synthetic_refusal", "Synthetic refusal", status=409)

    monkeypatch.setattr(world.services.executors, "run_task", fail)
    first = _post(world, {**body, "approval_id": approval})
    assert first.status_code == 409
    assert world.services.user_approvals.peek(approval)["state"] == "consumed"
    second = _post(world, {**body, "approval_id": approval})
    assert second.status_code == 409
    assert second.json()["detail"]["details"]["cause"] == "approval_not_valid"
    assert world.fake_cli.calls() == []


def test_approved_click_cannot_change_the_folder_or_its_permission(world, tmp_path):
    world.configure(("claude_cli",))
    first = register_folder(world, tmp_path / "one")
    second = register_folder(world, tmp_path / "two")
    body = launch_body("claude_cli", launch_ref="7" * 32, folder_id=first)
    approval = _click(world, _ask(world, body))
    moved = _post(world, {**body, "folder_id": second, "approval_id": approval})
    _assert_invalid_click(moved)
    assert world.services.tasks.list_tasks() == [] and world.fake_cli.calls() == []
    allow_write(world, first)                 # the person lets agents edit the folder after the click
    widened = _post(world, {**body, "approval_id": approval})
    _assert_invalid_click(widened)
    assert world.services.tasks.list_tasks() == [] and world.fake_cli.calls() == []
    assert world.services.user_approvals.peek(approval)["state"] == "approved"


def test_review_click_is_void_once_the_author_ran_again(world):
    world.configure(("claude_cli", "codex_cli"))
    first = launch_body("claude_cli", launch_ref="8" * 32)
    task_id = _post(world, {**first, "approval_id": _click(world, _ask(world, first))}).json()["task_id"]
    path = f"{GUI_LAUNCH}/{task_id}/review"
    review = {"confirmed": True, "executor_id": "codex_cli", "model": "gpt-6.1-sol"}
    approval = _click(world, _ask(world, review, path))
    follow = launch_body("claude_cli", task="Continue the summary.", follow_up_of=task_id)
    sent = _post(world, {**follow, "approval_id": _click(world, _ask(world, follow))})
    assert sent.status_code in (200, 202), sent.text
    stale = _post(world, {**review, "approval_id": approval}, path)
    _assert_invalid_click(stale)
    assert world.fake_cli.calls("codex") == []
    assert world.services.user_approvals.peek(approval)["state"] == "approved"


def test_chain_click_is_void_once_the_folder_permission_changed(world, tmp_path):
    world.configure(("claude_cli", "codex_cli"))
    folder_id = register_folder(world, tmp_path / "site")
    first = launch_body("claude_cli", launch_ref="9" * 32, folder_id=folder_id)
    task_id = _post(world, {**first, "approval_id": _click(world, _ask(world, first))}).json()["task_id"]
    path = f"{GUI_LAUNCH}/{task_id}/review"
    approval = _click(world, _ask(world, CHAIN, path))
    allow_write(world, folder_id)             # the plan would record another permission than the one confirmed
    refused = _post(world, {**CHAIN, "approval_id": approval}, path)
    _assert_invalid_click(refused)
    assert world.services.review_chain.status(task_id) is None
    assert world.fake_cli.calls("codex") == []
    assert len(world.services.tasks.list_tasks()) == 1


def test_chain_click_is_void_once_the_continuity_setting_changed(world, monkeypatch):
    world.configure(("claude_cli", "codex_cli"))
    first = launch_body("claude_cli", launch_ref="a" * 32)
    task_id = _post(world, {**first, "approval_id": _click(world, _ask(world, first))}).json()["task_id"]
    path = f"{GUI_LAUNCH}/{task_id}/review"
    approval = _click(world, _ask(world, CHAIN, path))
    settings = world.services.gui_settings
    saved = settings.resolve
    # the person changes the automatic continuity the chain's plan keeps, after the click
    monkeypatch.setattr(settings, "resolve",
                        lambda kind: {**saved(kind), "mode": "auto"} if kind == "continuity" else saved(kind))
    refused = _post(world, {**CHAIN, "approval_id": approval}, path)
    _assert_invalid_click(refused)
    assert world.services.review_chain.status(task_id) is None
    assert world.fake_cli.calls("codex") == []
    assert len(world.services.tasks.list_tasks()) == 1


@needs_node
@pytest.mark.parametrize("step, failure", [
    ("challenge", "new ApiError({ status: 409, code: 'invalid_state', details: {} })"),
    ("challenge", "new ApiError({})"),
    ("decision", "new ApiError({ status: 404, code: 'not_found' })"),
])
def test_a_click_that_fails_before_the_retry_stays_a_click_failure(step, failure):
    # The review card keeps its draft for a click failure (new-session.js); a refused challenge or a lost network is one.
    root = Path(__file__).resolve().parents[1] / "multiagent/gui/static/js"
    script = f"""
      import {{ launchWithClick }} from {json.dumps((root / "launch-click.js").as_uri())};
      import {{ ApiError }} from {json.dumps((root / "api.js").as_uri())};
      const calls = [];
      const post = async (path, token, body) => {{
        calls.push(path);
        if (path === '/launch')
          throw new ApiError({{ status: 409, code: 'invalid_state', details: {{ reason: 'user_click_required',
            cause: 'executor_launch_click', approval_id: 'ap1', sha256: 'digest' }} }});
        if (path.endsWith({json.dumps("/" + step)})) throw {failure};
        if (path.endsWith('/challenge')) return {{ code: 'code', sha256: 'digest' }};
        return {{ state: 'approved' }};
      }};
      try {{ await launchWithClick('/launch', 'token', {{ confirmed: true }}, post); console.log('null'); }}
      catch (error) {{ console.log(JSON.stringify({{ calls, code: error.code, details: error.details }})); }}
    """
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                          timeout=15, check=False)
    assert done.returncode == 0, done.stderr
    caught = json.loads(done.stdout)
    assert caught is not None and caught["details"]["reason"] == "user_click_required"
    assert caught["calls"].count("/launch") == 1            # nothing is posted again without the click
    original = {"challenge": "invalid_state" if "409" in failure else "network_error", "decision": "not_found"}[step]
    assert caught["code"] == original                        # its own code still chooses the text
