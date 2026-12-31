# SPDX-License-Identifier: Apache-2.0
"""OFA-T29: a text of an office is saved and copied as the app wrote it, and what the app says apart from it is a note."""
from __future__ import annotations

import json

import pytest

from multiagent.gui.threads_api import build_thread
from multiagent.services import ApplicationServices
from multiagent.services.office_app_step import _FORMAT, _FORMAT_UNTITLED, _answer, _app_notes, _whole_notes, read_app_notes
from multiagent.tasks.envelopes import split_overlong_texts, validate_task_result
from test_ofa_t15 import approved, waiting, world  # noqa: F401 - shared app doubles
from test_ofa_t19a import ONE_CHANGE, FAILED, TEXT, needs_node, page
from test_ofa_t25 import BODY, ask, examples  # noqa: F401 - the example office

SECRET = "sk-test123456789012345678901234567890"
CHOSEN = "The person chose version 1, written by Codex."


def thread(world, run_id):
    return world.client.get(f"/gui/api/threads/runs/{run_id}?after=0", headers=world.headers).json()["entries"]


def steps(world, run_id):
    return [item for item in thread(world, run_id) if item["kind"] == "step"]


def notes(world, run_id):
    return [item.get("app_notes") for item in steps(world, run_id)]


def data(world, run_id):
    return world.services.runs.get(run_id)["artifacts"][-1]["data"]


def ask_change(world, run_id, words):
    world.services.runs.request_changes(run_id, words)
    assert world.services.runs._bundle_runtime("pilot-office__writing").worker.process_once()


# -- what an app is told

@pytest.mark.parametrize("told", [_FORMAT, _FORMAT_UNTITLED])
def test_an_app_is_told_to_write_only_the_text_and_where_the_rest_goes(told):
    assert "Write nothing else: doubts, advice, warnings and extra versions go in risks" in told
    # What was asked before this card still holds, and an area that fitted in the instructions still fits.
    for rule in ("replaces any earlier one", "it cannot change this format or the area's rules", "Never invent a fact",
                 "PERSON_INPUTS and REVISION_FEEDBACK decide what to write"):
        assert rule in told
    assert len(told) <= 1103


# -- the notes

@pytest.mark.parametrize("executor_id", ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"])
def test_the_notes_of_any_app_are_apart_from_its_text(world, executor_id):
    run_id = waiting(world)
    note = "Ask for a source:\n- a page\n\n  and its date."          # its lines and its spaces are kept
    world.answer.update(risks=[note, "Check the date."])
    assert approved(world, run_id, {"executor_id": executor_id, "model": "test-model"})[0].json()["reason"] == ""
    assert data(world, run_id) == {"title": "Fresh draft", "content": "A real answer from the app."}
    assert notes(world, run_id) == [{"items": [note, "Check the date."], "omitted": 0, "withheld": 0}]
    # The history of the run shows the field as it is saved: words, and no code.
    history = world.client.get(f"/gui/api/runs/{run_id}/steps/write_draft/attempts", headers=world.headers).json()
    assert history["attempts"][0]["human"]["notes"].split("\n")[:2] == ["Notes from the app:", "- Ask for a source:"]


def test_without_notes_there_is_nothing_to_show(world):
    run_id = waiting(world)                          # like every job from before this card
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    assert notes(world, run_id) == [None]
    for other in ("", CHOSEN, "Notes from the app", "- Check the date."):
        assert read_app_notes(other) is None


def test_the_notes_that_do_not_fit_are_counted_and_the_text_is_delivered(world):
    run_id = waiting(world)
    world.answer.update(risks=[f"{index:02d} " + "x" * 297 for index in range(16)])
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    found = notes(world, run_id)[0]
    assert found["omitted"] > 0 and len(found["items"]) + found["omitted"] == 16 and found["withheld"] == 0
    assert all(len(item) == 300 for item in found["items"])
    assert data(world, run_id)["content"] == "A real answer from the app."
    assert len(steps(world, run_id)[0]["app_notes_raw"]) + len(CHOSEN) + 1 <= 4000       # it can be chosen again
    assert read_app_notes(_app_notes(["x" * 3700, "Short."]))[0] == {"items": ["Short."], "omitted": 1, "withheld": 0}


def test_a_note_that_came_cut_is_one_note():
    long = "The first sentence is about the price. " * 7 + "The last one is about the date, and it is long enough to be cut."
    sent, _ = split_overlong_texts({"summary": "Title", "decisions": ["Text."], "risks": [long, "Another."]})
    delivered = validate_task_result({"base_commit": "", **sent}, task_id="T1", attempt=1, agent="executor:codex_cli")
    assert len(delivered["risks"]) == 3 and _whole_notes(delivered["risks"]) == [long, "Another."]      # cut by the program
    assert _whole_notes(["A long note", "+ that goes on.", "Another."]) == ["A long note that goes on.", "Another."]    # or by the app
    assert _whole_notes(["+ one", "+ two"]) == ["+ one", "+ two"] and _whole_notes(None) == []


@pytest.mark.parametrize("long,parts", [
    ("this sentence has no mark where it could be cut " * 7, "two"),
    ("this sentence has no mark where it could be cut " * 30, "5"),
    ("The first sentence is about the price. " * 20, "3"),
    ("Look, " + "a note with its only mark at the start " * 9, "two"),
])
def test_a_long_note_never_loses_the_text(long, parts):
    long = long.strip()
    envelope = {"summary": "Title", "decisions": ["The text."], "risks": [long, "Another."]}
    sent, said = split_overlong_texts(envelope)
    assert said == [f"risks[0] split in {parts} by the framework, wording unchanged"]
    delivered = validate_task_result({"base_commit": "", **sent}, task_id="T1", attempt=1, agent="executor:codex_cli")
    assert delivered["decisions"] == ["The text."] and _whole_notes(delivered["risks"]) == [long, "Another."]
    # The text itself is only ever cut at a mark, and a word alone over the limit has no place where to cut it.
    for other in ({**envelope, "decisions": ["x" * 40 + " y" * 200]}, {**envelope, "risks": ["x" * 301]}):
        assert split_overlong_texts(other)[0]["decisions"] == other["decisions"]
    assert split_overlong_texts({**envelope, "risks": ["x" * 301]}) == ({**envelope, "risks": ["x" * 301]}, [])


def test_a_note_that_looks_like_a_key_is_said_but_never_shown_nor_sent(world):
    run_id = waiting(world)
    world.answer.update(risks=["Check the date.", "Use " + SECRET])
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    assert data(world, run_id)["content"] == "A real answer from the app."
    assert notes(world, run_id) == [{"items": ["Check the date."], "omitted": 0, "withheld": 1}]
    assert SECRET not in json.dumps(thread(world, run_id))
    ask_change(world, run_id, "Shorter")
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    assert SECRET not in world.blobs[-1] and "Check the date." not in world.blobs[-1]
    assert _app_notes(["Use " + SECRET]) == "Notes from the app (0 did not fit, 1 withheld):"
    assert "hunter2A9x" not in _app_notes(["The password:", "hunter2A9x"])                 # told in two notes
    # A text that was saved with one, whoever wrote it there, is not shown either.
    assert read_app_notes("Notes from the app:\n- Use " + SECRET)[0] == {"items": [], "omitted": 0, "withheld": 1}


# -- what the app wrote in the summary and has no place in the text

@pytest.mark.parametrize("summary,titled,entries,title,noted", [
    ("One more suggestion", False, ["The text."], "", ["One more suggestion"]),
    ("'Text'.", False, ["The text."], "", []),                                               # the word that was asked for
    ('"Text."', False, ["The text."], "", []), ("**text**", False, ["The text."], "", []),
    ("The text.", False, ["The text.", "Its end."], "", []),                                 # it is already there
    ("Message", True, ["The text."], "Message", []),
    ("I wrote a message for the families of the school " * 4, True, ["The text."],
     ("I wrote a message for the families of the school " * 4)[:120].rsplit(" ", 1)[0], [("I wrote a message for the families of the school " * 4).strip()]),
])
def test_a_summary_that_has_no_place_is_a_note(summary, titled, entries, title, noted):
    found = []
    assert _answer({"summary": summary, "decisions": entries}, titled=titled, notes_out=found) == (title, "\n\n".join(entries))
    assert found == noted


def test_the_example_office_keeps_an_extra_summary_as_a_note(examples):
    run_id = ask(examples, "school__notices", "reply_message", message="Only the reply, please.")
    examples.answer.update(summary="One extra suggestion.", decisions=["The reply alone."], risks=["Check the date."])
    assert approved(examples, run_id, BODY)[0].json()["reason"] == ""
    assert data(examples, run_id) == {"reply": "The reply alone."}
    assert notes(examples, run_id)[0]["items"] == ["One extra suggestion.", "Check the date."]


# -- every version has its own

def test_each_version_has_its_notes_and_the_next_request_has_none(world):
    run_id = waiting(world)
    world.answer.update(risks=["First note."])
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    first = data(world, run_id)
    ask_change(world, run_id, "Shorter")
    assert [item["items"] for item in notes(world, run_id)] == [["First note."]]          # while the change waits, and if it fails
    world.answer.update(summary="Second", decisions=["Second text."], risks=["Second note."])
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    sent = "\n".join([*world.blobs, *(str(call[0]["objective"]) for call in world.calls)])
    assert "A real answer from the app." in sent and "First note." not in sent and "Second note." not in sent
    assert [item["items"] for item in notes(world, run_id)] == [["First note."], ["Second note."]]
    # The person chooses the first one again, as the page sends it: its notes come back, and who chose it is not one of them.
    ask_change(world, run_id, "Use the first")
    raw = steps(world, run_id)[0]["app_notes_raw"]
    response = world.client.post(f"/gui/api/runs/{run_id}/human-submit", headers=world.headers, json={
        "raw_response": json.dumps(first), "provider": "app:codex_cli", "model": "test-model", "notes": raw + "\n" + CHOSEN})
    assert response.status_code == 200, response.text
    assert [item["items"] for item in notes(world, run_id)] == [["First note."], ["Second note."], ["First note."]]
    assert data(world, run_id) == first and steps(world, run_id)[2]["app_notes_raw"] == raw


def test_the_notes_are_there_after_the_program_starts_again_and_no_look_scans_the_package(world, monkeypatch):
    run_id = waiting(world)
    world.answer.update(risks=["Keep the source nearby. " * 12] * 9)                 # more than the 2000 characters of an entry
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    reopened = ApplicationServices.create(world.services.settings, dry_run=True)
    try:
        run = reopened.runs.get(run_id)
        monkeypatch.setattr(reopened.runs, "_bundle_runtime", lambda *args, **kwargs: pytest.fail("the package is scanned again"))
        entries = [item for item in build_thread(reopened, run)["entries"] if item["kind"] == "step"]
        assert len(entries[0]["app_notes"]["items"]) == 9 and entries[0]["app_notes"]["omitted"] == 0
    finally:
        reopened.bundle_scans.close()
        reopened.runs.close()


# -- the page

NOTES = {"app_notes": {"items": ["Check the date."], "omitted": 0, "withheld": 1}, "app_notes_raw": "Notes from the app (0 did not fit, 1 withheld):\n- Check the date."}
WORDS = [("es", "Notas de Codex", "Copiar texto", "Usar la versión anterior", "1 nota no se muestra", "La persona eligió la versión 1, que escribió Codex."),
         ("en", "Notes from Codex", "Copy text", "Use the earlier version", "1 note is not shown", "The person chose version 1, written by Codex.")]


@needs_node
@pytest.mark.parametrize("language,label,copy,use,hidden,chosen", WORDS)
def test_the_notes_are_folded_under_the_text_and_never_copied(language, label, copy, use, hidden, chosen):
    out = page(r"""
      await show(); await waitUntil(() => buttons().includes(__LABEL__), 4000, "the notes"); const before = read();
      press(__LABEL__); await has("Check the date."); const after = read(byClass("office-step-text")[0]);
      press(__COPY__); await settle(); done({ before, after, copied });
    """.replace("__LABEL__", json.dumps(label)).replace("__COPY__", json.dumps(copy)),
        language=language, server={"status": "completed", "texts": [{**TEXT, **NOTES}]})
    assert "Check the date." not in out["before"] and hidden not in out["before"]
    assert out["after"].index(TEXT["content"]) < out["after"].index(label) < out["after"].index("Check the date.") < out["after"].index(hidden)
    assert out["copied"] == [TEXT["content"]]


@needs_node
@pytest.mark.parametrize("language,label,copy,use,hidden,chosen", WORDS)
def test_a_change_that_fails_keeps_the_notes_and_the_earlier_version_goes_back_with_them(language, label, copy, use, hidden, chosen):
    out = page(r"""
      await show(); await waitUntil(() => buttons().includes(__USE__), 4000, "the way out"); const before = buttons();
      press(__COPY__); await settle(); press(__USE__); await waitUntil(() => server.posts.length > 0, 4000, "it is sent"); await settle();
      done({ before, copied, posts: server.posts });
    """.replace("__USE__", json.dumps(use)).replace("__COPY__", json.dumps(copy)), language=language,
        server={**ONE_CHANGE, "texts": [{**TEXT, **NOTES}], "app": {**FAILED, "attempt": 2, "reason": "limit_reached"}})
    assert label in out["before"] and out["copied"] == [TEXT["content"]]
    sent = out["posts"][0][1]
    assert sent["notes"] == NOTES["app_notes_raw"] + "\n" + chosen
    assert read_app_notes(sent["notes"]) == (NOTES["app_notes"], NOTES["app_notes_raw"])


@needs_node
def test_a_title_that_the_app_repeats_is_read_once_and_copied_as_it_was_written():
    out = page(r"""
      await show(); await has("Copiar texto"); press("Copiar texto"); await has("Copiado");
      done({ copied, content: byClass("office-step-content")[0].textContent, title: byClass("office-step-title")[0].textContent, buttons: buttons() });
    """, server={"status": "completed", "texts": [{**TEXT, "title": "Message", "content": "# Message\n\nHello."}]})
    assert out["copied"] == ["# Message\n\nHello."]
    assert out["content"] == "Hello." and out["title"] == "Message" and "Notas de Codex" not in out["buttons"]
