"""GUI5-T77: finished chats and inbox steps use reader-facing words."""

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR


JS = STATIC_DIR / "js"
NODE = shutil.which("node")


def test_chat_tracks_only_live_session_registration_and_owns_its_heading():
    chat = (JS / "new-session.js").read_text(encoding="utf-8")
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "sessions.length === 0 && canRegisterSession" in chat
    assert "${tracking.data.task.state} · ${tracking.data.task.status}" not in chat
    assert "${attemptOutcome}</p>" not in chat
    assert "open=${!simple && !taskEnded}" in chat
    assert "${!reopenId && !launched && !run && html`<p class=${simple ? \"sr-only\" : \"ns-lead\"}" in chat
    assert 'const showHeading = !(creating && (mode === "simple" || route.kind === "exec"))' in main
    assert "const ownHeading = simple || Boolean(reopenId)" in chat


def test_first_steps_and_pending_use_translated_server_codes():
    start = (JS / "start-model.js").read_text(encoding="utf-8")
    pending = (JS / "pending-model.js").read_text(encoding="utf-8")
    view = (JS / "pending.js").read_text(encoding="utf-8")
    assert 'const key = "start.step." + step.id' in start
    assert "itemTitle(item, false)" in view
    assert "reasonText(item, false)" in view
    assert "pending.reason.approval_unknown" in pending
    for lang in ("en", "es"):
        start_words = (STATIC_DIR / "i18n" / lang / "start.js").read_text(encoding="utf-8")
        pending_words = (STATIC_DIR / "i18n" / lang / "pending.js").read_text(encoding="utf-8")
        for step in ("install", "try_mock", "connect", "activate", "real_run"):
            assert f'"start.step.{step}"' in start_words
        for code in ("secret_send", "osv_query", "bundle_load", "memory_trust", "memory_conflict",
                     "memory_delete", "result_recover", "group_authorize", "content_review", "review"):
            assert f'"pending.reason.approval.{code}"' in pending_words or f'"pending.reason.run.{code}"' in pending_words


def test_start_displays_local_times_and_restart_message():
    model = (JS / "start-model.js").read_text(encoding="utf-8")
    view = (JS / "start.js").read_text(encoding="utf-8")
    assert "export function displayTimesText(status)" in model
    assert "const text = displayTimesText(status)" in view
    assert 't("start.restart_required")' in view


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_run_review_code_is_a_step_review_in_both_languages():
    source = f"""
      const ui = await import({json.dumps((JS / 'i18n.js').as_uri())});
      const pending = await import({json.dumps((JS / 'pending-model.js').as_uri())});
      const item = {{ type: 'run', reason: 'review', reason_code: 'review' }};
      ui.setLanguage('en'); const en = pending.reasonText(item);
      ui.setLanguage('es'); const es = pending.reasonText(item);
      console.log(JSON.stringify({{ en, es }}));
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", source], cwd=STATIC_DIR,
                            capture_output=True, text=True, encoding="utf-8", check=True)
    assert json.loads(result.stdout) == {
        "en": "A step waits for you to review its result.",
        "es": "Un paso espera que revises su resultado.",
    }


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_advanced_approvals_keep_the_task_the_attempt_and_the_server_detail():
    recover = {"type": "approval", "reason_code": "result_recover", "subject": None,
               "title": "Recover a task result: task-7, attempt 2", "reason": "The result of codex_cli was not recorded."}
    group = {"type": "approval", "reason_code": "group_authorize", "subject": "Menu",
             "title": "Authorize the group: Menu", "reason": "Its 3 tasks will be able to start."}
    source = f"""
      const ui = await import({json.dumps((JS / 'i18n.js').as_uri())});
      const pending = await import({json.dumps((JS / 'pending-model.js').as_uri())});
      const items = {json.dumps([recover, {**recover, "title": "Recover a task result"}, group])};
      const draw = (lang) => {{ ui.setLanguage(lang); return items.map((item) => pending.itemTitle(item, false)); }};
      console.log(JSON.stringify({{ en: draw('en'), es: draw('es'), notes: items.map(pending.reasonCodeTitle) }}));
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", source], cwd=STATIC_DIR,
                            capture_output=True, text=True, encoding="utf-8", check=True)
    out = json.loads(result.stdout)
    assert out["en"] == ["Recover a task result: task-7, attempt 2", "Recover a task result", "Authorize group: Menu"]
    assert out["es"][:2] == ["Recuperar resultado de una tarea: task-7, intento 2", "Recuperar resultado de una tarea"]
    assert out["notes"] == [recover["reason"], recover["reason"], group["reason"]]   # which app, how many tasks
