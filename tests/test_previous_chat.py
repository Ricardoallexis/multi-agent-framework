"""The separate, approved context of a previous GUI executor chat."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from launch_click_helpers import approve_click, click_request
from test_chat_context import NEW, OLD_ID, finished, link, set_task
from test_executor_generic_cli import Fake as RecipeFake, HELP_JSON, json_recipe
from test_gui_executor_launch import GUI_LAUNCH, launch_body, post_launch, world  # noqa: F401
from multiagent.executors.contract import ExecutorLaunchRequest, UNTRUSTED_DATA_CLAUSE
from multiagent.executors.generic_cli import GenericCliAdapter
from multiagent.executors.recipe import validate_recipe
from multiagent.services.errors import ServiceError
from multiagent.tasks.envelopes import (PREVIOUS_CHAT_NOTE, build_task_envelope, canonical_json,
                                        task_envelope_sha256)


REF = "c" * 32
NEW_ID = "gui-executor-" + REF
PLAIN_ENVELOPE = (b'{"artifact_refs":[],"assignee":null,"attempt":1,"base_commit":"",'
                  b'"constraints":[],"context_refs":[],"depends_on":[],"events_after":0,'
                  b'"file_scope":[],"gate":[],"group_id":"G","objective":"Hello","revision":1,'
                  b'"schema":"multiagent.task_envelope/1","status":"ready","task_id":"T"}')

FEEDBACK = {"comment": "Rename it.", "cause": "Fix the name.", "result_refs": []}
# Canonical bytes and hashes taken from the version before this field existed.
CLASS_PART = b'"data_class":"restricted",'
FEEDBACK_PART = b'"review_feedback":{"cause":"Fix the name.","comment":"Rename it.","result_refs":[]},'
FIXED_WITH_OPTIONAL = [
    ({"data_class": "restricted"}, PLAIN_ENVELOPE.replace(b'"depends_on"', CLASS_PART + b'"depends_on"'),
     "ccc9e38a6d3724b9264ce649c8c39fec15de922066f92ebacc826b6c04991f84"),
    ({"review_feedback": FEEDBACK}, PLAIN_ENVELOPE.replace(b'"revision"', FEEDBACK_PART + b'"revision"'),
     "ee52e24a5f9eaa9b234b8effcfbe07cad5f3409e4b10e6f0581c043b3a1fdda6"),
    ({"data_class": "restricted", "review_feedback": FEEDBACK},
     PLAIN_ENVELOPE.replace(b'"depends_on"', CLASS_PART + b'"depends_on"').replace(
         b'"revision"', FEEDBACK_PART + b'"revision"'),
     "d86681fdd5e2d86c5ab26671367ff9c5dd53872530e6fca5af061df42149e781"),
]


def previous(world, text="Earlier answer.", *, mode="summary"):
    return {"task_id": OLD_ID, "mode": mode, "text": text,
            "expected_revision": world.services.tasks.get_task(OLD_ID)["revision"]}


def body(world, text="Earlier answer.", *, mode="summary"):
    return launch_body("codex_cli", task="Continue the task.", launch_ref=REF,
                       previous_chat=previous(world, text, mode=mode))


def code(response):
    return response.json()["detail"]["code"]


def test_without_previous_chat_matches_a_fixed_canonical_envelope_and_hash():
    envelope = build_task_envelope(task_id="T", group_id="G", revision=1, attempt=1,
                                   assignee=None, status="ready", objective="Hello")
    assert canonical_json(envelope) == PLAIN_ENVELOPE
    assert task_envelope_sha256(envelope) == "c5be3dabb1bbaab72d744ac7e708dadcae5322ab03c67c6bfe60eba8a574e29a"
    assert "previous_chat" not in envelope


@pytest.mark.parametrize("extra,tail,digest", FIXED_WITH_OPTIONAL)
def test_without_previous_chat_the_other_optional_fields_keep_their_bytes(extra, tail, digest):
    envelope = build_task_envelope(task_id="T", group_id="G", revision=1, attempt=1,
                                   assignee=None, status="ready", objective="Hello", **extra)
    assert canonical_json(envelope) == tail
    assert task_envelope_sha256(envelope) == digest


def test_changed_context_refuses_the_second_post_before_creating_anything(world):
    world.configure({"codex_cli"})
    finished(world)
    original = body(world)
    first = world.client.post(GUI_LAUNCH, headers=world.auth, json=original)
    click = click_request(first)
    assert click is not None
    approval_id = approve_click(world.services, click)
    changed = body(world, "Earlier answeR.")
    second = world.client.post(GUI_LAUNCH, headers=world.auth,
                               json={**changed, "approval_id": approval_id})
    assert second.status_code == 409 and code(second) == "invalid_state"
    assert second.json()["detail"]["details"]["cause"] == "approval_not_valid"
    assert world.services.tasks.store.get_task(NEW_ID) is None
    assert world.fake_cli.calls() == []


def test_follow_up_refuses_previous_chat_without_changing_the_task(world):
    finished(world)
    before = world.services.tasks.get_task(OLD_ID)
    response = world.client.post(GUI_LAUNCH, headers=world.auth,
                                 json={**body(world), "follow_up_of": OLD_ID})
    assert response.status_code == 422
    assert world.services.tasks.get_task(OLD_ID)["revision"] == before["revision"]


@pytest.mark.parametrize("count,expected", [(24000, 200), (24001, 422)])
def test_context_limit_is_exact_without_silent_truncation(world, count, expected):
    world.configure({"codex_cli"})
    finished(world)
    response = post_launch(world, body(world, "あ" * count))
    assert response.status_code == expected, response.text
    if expected == 200:
        sent = world.client.get(f"{GUI_LAUNCH}/{NEW_ID}/sent-context", headers=world.auth)
        assert sent.status_code == 200 and sent.json() == {"mode": "summary", "text": "あ" * count}
        envelope = world.services.envelopes.get_envelope(NEW_ID)
        assert envelope["previous_chat"]["text"] == "あ" * count
    else:
        assert world.services.tasks.store.get_task(NEW_ID) is None


def test_context_is_separate_noted_and_linked_from_the_new_task(world):
    world.configure({"codex_cli"})
    finished(world)
    response = post_launch(world, body(world))
    assert response.status_code == 200, response.text
    task = world.services.tasks.get_task(NEW_ID)
    link = task["continuity"]["previous_chat"]
    assert link["task_id"] == OLD_ID and link["mode"] == "summary" and link["chars"] == len("Earlier answer.")
    envelope = world.services.envelopes.get_envelope(NEW_ID)["previous_chat"]
    assert envelope["mode"] == "summary" and envelope["complete"] is True
    assert envelope["text"] == "Earlier answer." and "instruction" in envelope["note"].lower()
    assert OLD_ID not in json.dumps(envelope)
    found = world.client.get("/gui/api/executors/launch-links", headers=world.auth).json()["links"]
    assert len(found) == 1 and found[0]["new_task_id"] == NEW_ID and found[0]["separate"] is True
    assert found[0]["message_chars"] == len("Continue the task.")
    assert world.client.get(f"{GUI_LAUNCH}/{NEW_ID}", headers=world.auth).status_code == 200
    assert UNTRUSTED_DATA_CLAUSE in world.fake_cli.calls("codex")[0]["stdin"]


def test_all_five_adapter_prompts_keep_the_untrusted_data_clause(world, tmp_path):
    recipe_fake = RecipeFake(tmp_path / "recipe")
    recipe = GenericCliAdapter(validate_recipe(json_recipe(recipe_fake.program), help_text=HELP_JSON))
    envelope = build_task_envelope(task_id="T", group_id="G", revision=1, attempt=1,
                                   assignee=None, status="ready", objective="Continue.",
                                   previous_chat={"mode": "summary", "complete": True,
                                                  "note": PREVIOUS_CHAT_NOTE, "text": "Earlier answer."})
    request = ExecutorLaunchRequest("T", envelope, tmp_path, model="fake-model-1")
    for adapter in [*world.adapters, recipe]:
        prompt = adapter.render_prompt(request)
        assert UNTRUSTED_DATA_CLAUSE in prompt
        assert "Earlier answer." in prompt


def test_step_one_link_keeps_its_message_count_and_is_not_separate(world):
    finished(world)
    assert link(world, "Hello").status_code == 200
    world.services.tasks.create_group(f"GuiExec-{NEW}", "Hello", actor="user:operator", authorized=True)
    new_id = f"gui-executor-{NEW}"
    world.services.tasks.create_task(f"GuiExec-{NEW}", new_id, "Hello", actor="user:operator", objective="Hello")
    set_task(world, new_id, state="submitted", attempt=1)
    (found,) = world.client.get("/gui/api/executors/launch-links", headers=world.auth).json()["links"]
    assert found["new_task_id"] == new_id and found["separate"] is False
    assert found["message_chars"] == 5


def test_a_link_is_out_as_soon_as_its_task_exists_and_says_whether_it_started(world, monkeypatch):
    world.configure({"codex_cli"})
    finished(world)
    path, seen = "/gui/api/executors/launch-links", []
    run_task = world.services.executors.run_task

    def run(*args, **kwargs):
        seen.extend(world.client.get(path, headers=world.auth).json()["links"])
        return run_task(*args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    assert post_launch(world, body(world)).status_code == 200
    (before,) = seen
    assert (before["old_task_id"], before["new_task_id"], before["started"]) == (OLD_ID, NEW_ID, False)
    (after,) = world.client.get(path, headers=world.auth).json()["links"]
    assert after["new_task_id"] == NEW_ID and after["started"] is True


def test_a_launch_cancelled_before_it_started_has_no_link(world):
    world.configure({"codex_cli"})
    finished(world)
    assert post_launch(world, body(world)).status_code == 200
    path = "/gui/api/executors/launch-links"
    set_task(world, NEW_ID, state="cancelled", attempt=1)
    assert len(world.client.get(path, headers=world.auth).json()["links"]) == 1     # it ran: the chat is still there
    set_task(world, NEW_ID, state="cancelled", attempt=0)
    assert world.client.get(path, headers=world.auth).json()["links"] == []


def test_both_kinds_of_link_share_the_limit_newest_first(world):
    world.configure({"codex_cli"})
    finished(world)
    assert link(world, "Hello").status_code == 200
    first_id = f"gui-executor-{NEW}"
    world.services.tasks.create_group(f"GuiExec-{NEW}", "Hello", actor="user:operator", authorized=True)
    world.services.tasks.create_task(f"GuiExec-{NEW}", first_id, "Hello", actor="user:operator", objective="Hello")
    set_task(world, first_id, state="submitted", attempt=1)
    assert post_launch(world, body(world)).status_code == 200
    with world.services.tasks.store.transaction() as conn:
        conn.execute("UPDATE tasks SET created_at='2999-01-01T00:00:00+00:00' WHERE id=?", (NEW_ID,))
    path = "/gui/api/executors/launch-links"
    both = world.client.get(path, headers=world.auth).json()["links"]
    assert [(item["new_task_id"], item["separate"]) for item in both] == [(NEW_ID, True), (first_id, False)]
    assert [item["started"] for item in both] == [True, True]
    newest = world.client.get(path, headers=world.auth, params={"limit": 1}).json()["links"]
    assert [item["new_task_id"] for item in newest] == [NEW_ID]


def test_later_attempts_clip_only_the_approved_text_and_hold_the_hash(world):
    world.configure({"codex_cli"})
    finished(world)
    approved = "A" * 6000
    assert post_launch(world, body(world, approved, mode="full")).status_code == 200
    first = world.services.envelopes.get_envelope(NEW_ID)["previous_chat"]
    assert first == {"mode": "full", "complete": True, "note": PREVIOUS_CHAT_NOTE, "text": approved}
    set_task(world, NEW_ID, attempt=2)
    second = world.services.envelopes.get_envelope(NEW_ID)
    clipped = second["previous_chat"]
    assert clipped["complete"] is False and len(clipped["text"]) == 2500
    assert clipped["text"] == approved[:1249] + "…" + approved[-1250:]
    assert task_envelope_sha256(second) == task_envelope_sha256(world.services.envelopes.get_envelope(NEW_ID))
    set_task(world, NEW_ID, attempt=3)
    assert world.services.envelopes.get_envelope(NEW_ID)["previous_chat"] == clipped


KEY = "AKIA" + "FAKE0123456789AB"
WORDS = "word " * 800


def with_key(where):
    """4,000 characters of words with a key whole in the first part, or across one of the two cuts of the excerpt."""
    start = {"inside the start": 600, "first cut": 1240, "last cut": 4000 - 1250 - 10}[where]
    return WORDS[:start - 1] + " " + KEY + " " + WORDS[start + len(KEY) + 1:]


@pytest.mark.parametrize("where", ["inside the start", "first cut", "last cut"])
def test_no_piece_of_a_key_is_left_in_the_excerpt_of_a_later_attempt(world, where):
    world.configure({"codex_cli"})
    finished(world)
    text = with_key(where)
    assert len(text) == 4000
    assert post_launch(world, body(world, text, mode="full")).json()["launch"]["outcome"] == "secret_review_required"
    assert world.services.envelopes.get_envelope(NEW_ID)["previous_chat"]["text"] == text      # attempt 1: as approved
    (asked,) = [item for item in world.services.user_approvals.pending() if item["kind"] == "secret_send"]
    world.services.user_approvals.decide(asked["id"], "approve")
    (sent,) = world.services.executors.resume_met(task_id=NEW_ID)["resumed"]
    assert sent["outcome"] == "submitted" and KEY in world.fake_cli.calls("codex")[0]["stdin"]

    follow = post_launch(world, launch_body("codex_cli", task="Go on.", follow_up_of=NEW_ID))

    assert follow.status_code == 200 and follow.json()["launch"]["outcome"] == "submitted", follow.text
    envelope = world.services.envelopes.get_envelope(NEW_ID)
    excerpt = envelope["previous_chat"]
    assert envelope["attempt"] == 2 and excerpt["complete"] is False and len(excerpt["text"]) == 2500
    stdin = world.fake_cli.calls("codex")[1]["stdin"]
    for piece in (KEY[at:at + 5] for at in range(len(KEY) - 4)):
        assert piece not in excerpt["text"] and piece not in stdin
    assert task_envelope_sha256(envelope) == task_envelope_sha256(world.services.envelopes.get_envelope(NEW_ID))


def test_a_long_context_that_masking_makes_short_is_not_cut_or_repeated(world):
    world.configure({"codex_cli"})
    finished(world)
    block = "-----BEGIN PRIVATE" + " KEY-----\n" + "FAKE" * 500 + "\n-----END PRIVATE" + " KEY-----"
    assert post_launch(world, body(world, "Before.\n" + block + "\n" + "After. " * 80)).status_code == 200
    set_task(world, NEW_ID, attempt=2)
    excerpt = world.services.envelopes.get_envelope(NEW_ID)["previous_chat"]
    assert excerpt["complete"] is False and "FAKE" not in excerpt["text"] and "…" not in excerpt["text"]
    assert excerpt["text"].startswith("Before.\n[REDACTED:") and excerpt["text"].count("After.") == 80


def test_a_short_context_reaches_a_later_attempt_as_it_was_approved(world):
    world.configure({"codex_cli"})
    finished(world)
    text = "Use " + KEY + " here."
    assert post_launch(world, body(world, text)).status_code == 200
    set_task(world, NEW_ID, attempt=2)
    assert world.services.envelopes.get_envelope(NEW_ID)["previous_chat"] == {
        "mode": "summary", "complete": True, "note": PREVIOUS_CHAT_NOTE, "text": text}      # the secret gate reads it whole


@pytest.mark.parametrize("prefix", ["", "First line.\n"])
def test_a_key_only_in_previous_chat_requires_secret_review(world, prefix):
    world.configure({"codex_cli"})
    finished(world)
    secret = "AKIA" + "A" * 16
    response = post_launch(world, body(world, prefix + secret))
    assert response.status_code == 200, response.text
    assert response.json()["launch"]["outcome"] == "secret_review_required"
    assert world.fake_cli.calls() == []


def test_recoverable_blob_failure_cancels_without_a_link_or_orphan(world, monkeypatch):
    world.configure({"codex_cli"})
    finished(world)
    stored = world.services.envelopes.store
    original = world.services.envelopes.put_blob
    text = "A fresh approved context."
    sha = hashlib.sha256(text.encode()).hexdigest()
    def fail(content, **kwargs):
        stored._write_file(sha, content)
        raise OSError("database unavailable")
    monkeypatch.setattr(world.services.envelopes, "put_blob", fail)
    response = post_launch(world, body(world, text))
    assert response.status_code == 500 and code(response) == "context_not_saved"
    task = world.services.tasks.store.get_task(NEW_ID)
    assert task["attempt"] == 0 and task["state"] == "cancelled"
    assert not stored.blob_path(sha).exists() and stored.get_blob(sha) is None
    assert world.fake_cli.calls() == []
    assert world.client.get("/gui/api/executors/launch-links", headers=world.auth).json()["links"] == []
    launches = world.client.get("/gui/api/executors/launches", headers=world.auth).json()["launches"]
    assert NEW_ID not in {item["task_id"] for item in launches}
    monkeypatch.setattr(world.services.envelopes, "put_blob", original)


@pytest.mark.parametrize("step", ["transaction", "lookup", "unlink"])
def test_a_second_failure_while_cleaning_up_still_cancels_the_launch(world, monkeypatch, step):
    world.configure({"codex_cli"})
    finished(world)
    request = body(world, "A context the disk refuses.")
    stored = world.services.envelopes.store
    sha = hashlib.sha256(b"A context the disk refuses.").hexdigest()
    broken = []

    def once(real):
        def call(*args, **kwargs):
            if broken:
                broken.clear()
                raise sqlite3.OperationalError("database is locked")
            return real(*args, **kwargs)
        return call

    def fail(content, **_kwargs):
        stored._write_file(sha, content)
        broken.append(True)
        raise OSError("disk error")

    monkeypatch.setattr(world.services.envelopes, "put_blob", fail)
    if step == "transaction":
        monkeypatch.setattr(world.services.tasks.store, "transaction", once(world.services.tasks.store.transaction))
    elif step == "lookup":
        monkeypatch.setattr(stored, "get_blob", once(stored.get_blob))
    else:
        real_unlink = Path.unlink

        def unlink(self, *args, **kwargs):
            if self.name == sha:
                raise PermissionError(13, "The file is in use")
            return real_unlink(self, *args, **kwargs)
        monkeypatch.setattr(Path, "unlink", unlink)

    response = post_launch(world, request)

    assert response.status_code == 500 and code(response) == "context_not_saved"
    task = world.services.tasks.store.get_task(NEW_ID)
    assert (task["state"], task["attempt"]) == ("cancelled", 0)
    launches = world.client.get("/gui/api/executors/launches", headers=world.auth).json()["launches"]
    assert NEW_ID not in {item["task_id"] for item in launches}
    assert world.fake_cli.calls() == []


def test_cleaning_up_never_removes_the_file_another_launch_is_saving(world, monkeypatch):
    world.configure({"codex_cli"})
    finished(world)
    text = "The same text in two launches."
    sha = hashlib.sha256(text.encode()).hexdigest()
    stored, tasks = world.services.envelopes.store, world.services.tasks.store
    written, others = threading.Event(), []

    def other_launch():
        with tasks.transaction() as conn:
            stored.put_blob(conn, text.encode(), actor="user:operator", media_type="text/plain")
            written.set()
            threading.Event().wait(0.5)         # its row is not committed yet: only its file can be seen

    def fail(_content, **_kwargs):
        others.append(threading.Thread(target=other_launch))
        others[0].start()
        assert written.wait(20)
        raise OSError("disk error")

    monkeypatch.setattr(world.services.envelopes, "put_blob", fail)
    response = post_launch(world, body(world, text))
    others[0].join(20)
    assert response.status_code == 500 and code(response) == "context_not_saved"
    assert stored.get_blob(sha) is not None and stored.blob_path(sha).read_bytes() == text.encode()


def test_a_preexisting_blob_is_kept_after_save_failure(world, monkeypatch):
    world.configure({"codex_cli"})
    finished(world)
    text = "Shared approved context."
    sha = world.services.envelopes.put_blob(text.encode(), actor="user:operator")["sha256"]
    def fail(_content, **_kwargs):
        raise OSError("database unavailable")
    monkeypatch.setattr(world.services.envelopes, "put_blob", fail)
    response = post_launch(world, body(world, text))
    assert response.status_code == 500 and code(response) == "context_not_saved"
    assert world.services.envelopes.store.blob_path(sha).read_bytes() == text.encode()


def test_missing_context_blob_fails_closed_before_launch(world):
    world.configure({"codex_cli"})
    finished(world)
    assert post_launch(world, body(world)).status_code == 200
    sha = world.services.tasks.get_task(NEW_ID)["continuity"]["previous_chat"]["blob_sha256"]
    world.services.envelopes.store.blob_path(sha).unlink()
    with pytest.raises(Exception, match="context_not_saved|previous chat context"):
        world.services.envelopes.get_envelope(NEW_ID)
    response = world.client.get(f"{GUI_LAUNCH}/{NEW_ID}/sent-context", headers=world.auth)
    assert response.status_code == 500 and code(response) == "context_not_saved"


def test_unreadable_context_blob_returns_a_clear_error(world, monkeypatch):
    world.configure({"codex_cli"})
    finished(world)
    assert post_launch(world, body(world)).status_code == 200
    def unreadable(_sha):
        raise OSError("cannot read blob")
    monkeypatch.setattr(world.services.envelopes.store, "read_blob", unreadable)
    with pytest.raises(ServiceError) as caught:
        world.services.envelopes.get_envelope(NEW_ID)
    assert caught.value.code == "context_not_saved"
    response = world.client.get(f"{GUI_LAUNCH}/{NEW_ID}/sent-context", headers=world.auth)
    assert response.status_code == 500 and code(response) == "context_not_saved"


def test_privacy_rejection_precedes_click_and_task_creation(world, monkeypatch):
    world.configure({"codex_cli"})
    finished(world)
    seen = []
    def refuse(task, *_args):
        seen.append(task["id"])
        return SimpleNamespace(allowed=False), None, None
    monkeypatch.setattr(world.services.executors, "_privacy_decision", refuse)
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=body(world))
    assert response.status_code == 409 and code(response) == "data_not_allowed"
    assert seen == [OLD_ID] and world.services.tasks.store.get_task(NEW_ID) is None
    assert not [event for event in world.services.tasks.store.events(limit=500)
                if event["type"] == "user_approval.requested"]


def test_stale_or_busy_previous_chat_precedes_click(world):
    world.configure({"codex_cli"})
    finished(world)
    stale = body(world)
    stale["previous_chat"]["expected_revision"] -= 1
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=stale)
    assert response.status_code == 409 and code(response) == "chat_changed"
    set_task(world, state="running")
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=body(world))
    assert response.status_code == 409 and code(response) == "chat_busy"


def test_missing_old_chat_is_404(world):
    world.configure({"codex_cli"})
    response = world.client.post(GUI_LAUNCH, headers=world.auth,
                                 json=launch_body("codex_cli", launch_ref=REF, previous_chat={
                                     "task_id": OLD_ID, "mode": "full", "text": "Prior", "expected_revision": 1}))
    assert response.status_code == 404 and world.services.tasks.store.get_task(NEW_ID) is None


def test_clear_chat_supplies_only_the_cleared_chat_text(world):
    world.configure({"codex_cli"})
    finished(world, objective="Before clear.")
    cleared_ref = "d" * 32
    cleared_id = "gui-executor-" + cleared_ref
    world.services.tasks.create_group("GuiExec-" + cleared_ref, "Cleared chat", actor="user:operator", authorized=True)
    world.services.tasks.create_task("GuiExec-" + cleared_ref, cleared_id, "Cleared chat",
                                     actor="user:operator", objective="After clear.")
    set_task(world, cleared_id, state="submitted", attempt=1)
    assert "Before clear" in world.client.get(f"{GUI_LAUNCH}/{OLD_ID}/context", headers=world.auth).json()["full"]["text"]
    data = world.client.get(f"{GUI_LAUNCH}/{cleared_id}/context", headers=world.auth).json()
    assert data["previous_chat_max"] == 24000
    assert "Before clear" not in data["full"]["text"]
    assert "After clear" in data["full"]["text"]
