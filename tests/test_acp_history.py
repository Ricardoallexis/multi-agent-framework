# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Saved ACP turns use only local synthetic data and never open an adapter."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from multiagent.services import acp_history
from multiagent.services.acp_history import AcpHistory, MAX_FILES, TEXT_LIMIT
from multiagent.services.runs import _AcpSink
from multiagent.executors.acp import AcpConsent
from multiagent.executors.transport import AgentEvent


def event(kind, text=""):
    return {"kind": kind, "tool_status": None, "data": {"text": text}}


def test_completed_turn_replays_prompt_and_joined_redacted_message(tmp_path):
    history = AcpHistory(tmp_path)
    identifier = "a" * 32
    history.create(identifier, "sample-area", "office/area")
    history.append_turn(identifier, [event("prompt", "question"),
                                     event("message", "password="), event("message", "sample-secret"),
                                     event("end_turn")])
    page = history.page(identifier)
    assert page["saved"] is True and page["active"] is False
    assert [item["kind"] for item in page["events"]] == ["prompt", "message", "end_turn"]
    assert page["events"][1]["data"]["text"].startswith("[REDACTED:")
    assert "sample-secret" not in (history.folder / f"{identifier}.jsonl").read_text(encoding="utf-8")
    assert page["redacted"] is True and page["incomplete"] is False
    assert history.page(identifier, 1)["events"][0]["cursor"] == 2


def test_acp_content_chunks_are_screened_together(tmp_path):
    history = AcpHistory(tmp_path)
    identifier = "9" * 32
    history.create(identifier, "sample-area", "office/area")
    live = [
        {"kind": "thought", "tool_status": None, "data": {"content": {"type": "text", "text": "password="}}},
        {"kind": "thought", "tool_status": None, "data": {"content": {"type": "text", "text": "sample-secret"}}},
        event("end_turn")]
    history.append_turn(identifier, live)
    assert history.page(identifier)["events"][0]["data"]["text"].startswith("[REDACTED:")
    assert live[0]["data"]["content"]["text"] == "password="


def test_list_content_chunks_are_screened_together(tmp_path):
    history = AcpHistory(tmp_path)
    identifier = "1" * 32
    history.create(identifier, "sample-area", "office/area")
    history.append_turn(identifier, [
        {"kind": "message", "data": {"content": [{"type": "text", "text": "password="}]}},
        {"kind": "message", "data": {"content": [{"type": "text", "text": "sample-secret"}]}},
        event("end_turn")])
    assert history.page(identifier)["events"][0]["data"]["text"].startswith("[REDACTED:")
    assert "sample-secret" not in (history.folder / f"{identifier}.jsonl").read_text(encoding="utf-8")


def test_mixed_text_and_content_chunks_are_screened_together(tmp_path):
    history = AcpHistory(tmp_path)
    identifier = "2" * 32
    history.create(identifier, "sample-area", "office/area")
    history.append_turn(identifier, [
        event("thought", "password="),
        {"kind": "thought", "data": {"content": {"type": "text", "text": "sample-secret"}}},
        event("end_turn")])
    assert history.page(identifier)["events"][0]["data"]["text"].startswith("[REDACTED:")


def test_prompt_secret_is_redacted_on_disk(tmp_path):
    history = AcpHistory(tmp_path)
    identifier = "3" * 32
    history.create(identifier, "sample-area", "office/area")
    history.append_turn(identifier, [event("prompt", "password=sample-secret"), event("end_turn")])
    disk = (history.folder / f"{identifier}.jsonl").read_text(encoding="utf-8")
    assert "sample-secret" not in disk
    assert history.page(identifier)["events"][0]["redacted"] is True


def test_a_secret_after_a_json_line_break_is_redacted_on_disk_too(tmp_path):   # SEC-T22: what the gate finds, the history hides
    history = AcpHistory(tmp_path)
    identifier = "4" * 32
    history.create(identifier, "sample-area", "office/area")
    text = r'Send {"note": "first line\nAKIAIOSFODNN7EXAMPLE"} to the service.'
    history.append_turn(identifier, [event("prompt", text), event("end_turn")])
    assert "AKIAIOSFODNN7EXAMPLE" not in (history.folder / f"{identifier}.jsonl").read_text(encoding="utf-8")
    assert "[REDACTED:" in history.page(identifier)["events"][0]["data"]["text"]


def test_tool_status_is_restricted_to_visible_states(tmp_path):
    history = AcpHistory(tmp_path)
    identifier = "4" * 32
    history.create(identifier, "sample-area", "office/area")
    statuses = ["pending", "in_progress", "completed", "failed", None, "unexpected"]
    history.append_turn(identifier, [
        {"kind": "tool", "tool_status": status, "data": {"title": "tool"}} for status in statuses])
    assert [item["tool_status"] for item in history.page(identifier)["events"]] == statuses[:-1] + [None]


def test_hidden_protocol_fields_are_not_saved(tmp_path):
    history = AcpHistory(tmp_path)
    identifier = "7" * 32
    history.create(identifier, "sample-area", "office/area")
    history.append_turn(identifier, [
        {"kind": "tool", "tool_status": "completed", "data": {
            "title": "Read", "content": {"type": "text", "text": "visible", "env": "hidden-value"},
            "credentials": "hidden-value", "locations": [{"path": "file.txt", "token": "hidden-value"}]}},
        event("end_turn")])
    assert "hidden-value" not in (history.folder / f"{identifier}.jsonl").read_text(encoding="utf-8")


def test_text_is_clipped_and_invalid_id_never_reaches_disk(tmp_path):
    history = AcpHistory(tmp_path)
    identifier = "b" * 32
    history.create(identifier, "sample-area", "office/area")
    history.append_turn(identifier, [event("prompt", "x" * (TEXT_LIMIT + 50)), event("end_turn")])
    assert history.page(identifier)["events"][0]["data"]["text"] == "x" * TEXT_LIMIT + "…"
    before = set(history.folder.iterdir())
    assert history.page("../bad") is None
    assert history.delete("../bad") is False
    assert set(history.folder.iterdir()) == before


def test_incomplete_tail_and_zero_file_do_not_break_list(tmp_path):
    history = AcpHistory(tmp_path)
    identifier = "c" * 32
    history.create(identifier, "sample-area", "office/area")
    history.append_turn(identifier, [event("prompt", "hello"), event("end_turn")])
    with (history.folder / f"{identifier}.jsonl").open("ab") as output:
        output.write(b'{"cursor":3')
    assert len(history.page(identifier)["events"]) == 2
    assert history.page(identifier)["incomplete"] is True
    (history.folder / ("d" * 32 + ".jsonl")).write_bytes(b"\x00" * 64)
    assert {row["id"]: row["unreadable"] for row in history.list()} == {
        identifier: True, "d" * 32: True}
    assert history.page("d" * 32) is None


def test_retention_count_age_size_and_deletion(tmp_path, monkeypatch):
    history = AcpHistory(tmp_path)
    old = "e" * 32
    history.create(old, "sample-area", "office/area")
    past = (datetime.now(timezone.utc) - timedelta(days=31)).timestamp()
    os.utime(history.folder / f"{old}.jsonl", (past, past))
    for number in range(MAX_FILES):
        history.create(f"{number:032x}", "sample-area", "office/area")
    assert history.page(old) is None
    assert len(history.list()) == MAX_FILES
    newest = "f" * 32
    history.create(newest, "sample-area", "office/area")
    assert len(history.list()) == MAX_FILES
    history.purge()
    assert len(history.list()) == MAX_FILES
    monkeypatch.setattr("multiagent.services.acp_history.MAX_BYTES",
                        (history.folder / f"{newest}.jsonl").stat().st_size + 5)
    with pytest.raises(OverflowError):
        history.append_turn(newest, [event("prompt", "hello")])
    monkeypatch.setattr("multiagent.services.acp_history.MAX_BYTES", 2 * 1024 * 1024)
    assert history.delete(newest) is True
    assert history.page(newest) is None
    assert history.delete_all() == MAX_FILES - 1
    assert history.list() == []


def clock(monkeypatch, **delta):
    """The system clock as the history reads it, moved by ``delta``. The dates of the files do not move."""
    class Moved(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(**delta)
    monkeypatch.setattr(acp_history, "datetime", Moved)


def saved(tmp_path, *identifiers, days_ago=0.0):
    history = AcpHistory(tmp_path)
    for identifier in identifiers:
        history.create(identifier, "sample-area", "office/area")
        history.append_turn(identifier, [event("prompt", "question"), event("end_turn")])
        past = (datetime.now(timezone.utc) - timedelta(days=days_ago)).timestamp()
        os.utime(history.folder / f"{identifier}.jsonl", (past, past))
    return history


def on_disk(history):
    return sorted(path.stem for path in history.folder.glob("*.jsonl"))


def test_a_jump_of_the_clock_deletes_no_conversation(tmp_path, monkeypatch):   # ORQ-T84
    ids = ["a" * 32, "b" * 32, "c" * 32]
    saved(tmp_path, *ids)
    clock(monkeypatch, days=40)
    for _ in range(3):                                      # the app starts three times with the wrong clock
        AcpHistory(tmp_path).purge()
    wrong = AcpHistory(tmp_path)
    assert on_disk(wrong) == ids
    assert wrong.list() == []                               # past retention by that clock: hidden, as before
    clock(monkeypatch)
    right = AcpHistory(tmp_path)
    right.purge()
    assert sorted(row["id"] for row in right.list()) == ids and right.page(ids[0])["saved"] is True
    assert sorted(path.name for path in right.folder.iterdir()) == [f"{name}.jsonl" for name in ids]   # no note is left
    clock(monkeypatch, days=80)                             # a later jump starts from zero: the first one is forgotten
    right.purge()
    assert on_disk(right) == ids


def test_a_conversation_past_retention_goes_one_day_after_the_first_start_that_sees_it(tmp_path, monkeypatch):
    old, fresh = "e" * 32, "d" * 32
    history = saved(tmp_path, old, days_ago=31)
    saved(tmp_path, fresh)
    history.purge()
    clock(monkeypatch, hours=23)
    AcpHistory(tmp_path).purge()
    assert on_disk(history) == [fresh, old]
    assert [row["id"] for row in history.list()] == [fresh] and history.page(old) is None
    clock(monkeypatch, hours=25)
    AcpHistory(tmp_path).purge()
    assert on_disk(history) == [fresh]
    assert [path.name for path in history.folder.iterdir()] == [f"{fresh}.jsonl"]


def test_a_conversation_used_again_starts_its_days_again(tmp_path, monkeypatch):
    identifier = "e" * 32
    history = saved(tmp_path, identifier, days_ago=31)
    history.purge()
    os.utime(history.folder / f"{identifier}.jsonl")        # it has a new message
    history.purge()
    assert [path.name for path in history.folder.iterdir()] == [f"{identifier}.jsonl"]
    clock(monkeypatch, days=31)
    history.purge()                                         # the first start that finds it past its days, again
    assert on_disk(history) == [identifier]


def test_a_note_from_the_future_does_not_keep_a_conversation_for_ever(tmp_path, monkeypatch):
    old = "e" * 32
    history = saved(tmp_path, old, days_ago=31)
    clock(monkeypatch, days=400)
    history.purge()
    clock(monkeypatch)
    history.purge()                                         # that note says 2028: this start counts as the first one
    clock(monkeypatch, hours=25)
    history.purge()
    assert on_disk(history) == []


@pytest.mark.parametrize("days", [40, -400])
def test_the_limits_by_number_and_by_size_work_at_once_whatever_the_clock_says(tmp_path, monkeypatch, days):
    ids = [f"{number:032x}" for number in range(6)]
    for age, identifier in enumerate(ids):
        saved(tmp_path, identifier, days_ago=age / 24)      # the first one is the newest
    history = AcpHistory(tmp_path)
    clock(monkeypatch, days=days)
    monkeypatch.setattr(acp_history, "MAX_FILES", 4)
    history.purge()
    assert on_disk(history) == ids[:4]
    with (history.folder / f"{ids[1]}.jsonl").open("ab") as output:
        output.write(b" " * 4096)
    monkeypatch.setattr(acp_history, "MAX_BYTES", 4096)
    history.purge()
    assert on_disk(history) == [ids[0], *ids[2:4]]


def test_a_person_deletes_at_once_a_conversation_that_waits_for_its_day(tmp_path):
    one, two, three = "1" * 32, "2" * 32, "3" * 32
    history = saved(tmp_path, one, two, three, days_ago=31)
    history.purge()
    assert on_disk(history) == [one, two, three]
    assert history.delete(one) is True and on_disk(history) == [two, three]
    assert history.delete_all() == 2
    assert list(history.folder.iterdir()) == []             # nor the note, which has their ids and dates
    history.purge()
    assert list(history.folder.iterdir()) == []


@pytest.mark.parametrize("damage", [b"", b"\x00" * 64, b"[1]", b'{"%s": 7}' % (b"e" * 32), b'{"%s": "soon"}' % (b"e" * 32),
                                    b'{"%s": "2026-01-01T00:00:00"}' % (b"e" * 32)],
                         ids=["empty", "zeros", "list", "number", "word", "no_zone"])
def test_a_damaged_note_starts_the_day_again(tmp_path, monkeypatch, damage):
    old = "e" * 32
    history = saved(tmp_path, old, days_ago=31)
    history.purge()
    note, = (path for path in history.folder.iterdir() if path.suffix != ".jsonl")
    note.write_bytes(damage)
    history.purge()
    assert on_disk(history) == [old]
    clock(monkeypatch, hours=25)
    history.purge()
    assert on_disk(history) == []


def test_a_note_that_cannot_be_written_deletes_nothing_and_stops_nothing(tmp_path, monkeypatch):
    old, new = "e" * 32, "f" * 32
    history = saved(tmp_path, old, days_ago=31)
    (history.folder / acp_history.NOTES_FILE).mkdir()
    history.purge()
    clock(monkeypatch, days=3)
    history.create(new, "sample-area", "office/area")
    assert on_disk(history) == [old, new]


def test_building_the_history_deletes_nothing_and_reads_hide_what_is_past_retention(tmp_path, monkeypatch):
    old, fresh = "e" * 32, "d" * 32
    first = AcpHistory(tmp_path)
    for identifier in (old, fresh):
        first.create(identifier, "sample-area", "office/area")
        first.append_turn(identifier, [event("prompt", "question"), event("end_turn")])
    past = (datetime.now(timezone.utc) - timedelta(days=31)).timestamp()
    os.utime(first.folder / f"{old}.jsonl", (past, past))
    history = AcpHistory(tmp_path)
    assert (history.folder / f"{old}.jsonl").is_file()
    assert history.page(old) is None
    assert history.page(fresh)["saved"] is True
    assert [row["id"] for row in history.list()] == [fresh]
    assert {row["id"] for row in history.list({old})} == {old, fresh}
    assert (history.folder / f"{old}.jsonl").is_file()
    history.purge()
    clock(monkeypatch, hours=25)      # ORQ-T84: a purge deletes by age what another one saw at least a day before
    history.purge()
    assert not (history.folder / f"{old}.jsonl").exists()
    assert (history.folder / f"{fresh}.jsonl").is_file()


def test_oversized_file_is_purged(tmp_path, monkeypatch):
    history = AcpHistory(tmp_path)
    identifier = "8" * 32
    history.create(identifier, "sample-area", "office/area")
    monkeypatch.setattr("multiagent.services.acp_history.MAX_BYTES", 100)
    history.purge()
    assert history.page(identifier) is None


def test_write_failure_reports_warning_without_interrupting_turn(tmp_path):
    class BrokenHistory:
        def append_turn(self, identifier, events):
            raise OSError("synthetic disk failure")

    sink = _AcpSink(AcpConsent(scope_id="office/area", allow_write=False, allow_always=False),
                    tmp_path, history=BrokenHistory(), identifier="a" * 32)
    sink.on_event(AgentEvent("prompt", data={"text": "hello"}))
    sink.on_event(AgentEvent("end_turn", data={"stop_reason": "end_turn"}))
    assert sink.history_warning == "history_not_saved"
    assert [item["kind"] for item in sink.page(0)] == ["prompt", "end_turn", "error"]


def test_the_header_carries_agent_only_for_an_own_agent_and_the_list_returns_it(tmp_path):
    history = AcpHistory(tmp_path)
    own, codex = "1" * 32, "2" * 32
    history.create(own, "sample-area", "office/area", "my-agent")
    history.create(codex, "sample-area", "office/area")
    assert json.loads((history.folder / f"{own}.jsonl").read_text(encoding="utf-8").splitlines()[0])["agent"] == "my-agent"
    assert "agent" not in json.loads((history.folder / f"{codex}.jsonl").read_text(encoding="utf-8").splitlines()[0])
    rows = {row["id"]: row for row in history.list()}
    assert rows[own]["agent"] == "my-agent" and "agent" not in rows[codex]
    assert history.page(own)["saved"] is True


def test_a_file_saved_before_the_agent_field_reads_and_lists_as_codex(tmp_path):
    history = AcpHistory(tmp_path)
    identifier = "3" * 32
    history.folder.mkdir(parents=True)
    old = {"schema": "maf.acp-history/1", "id": identifier, "bundle": "sample-area", "scope": "office/area",
           "office": "office", "area": "area", "started_at": "2026-11-20T10:00:00+00:00"}
    (history.folder / f"{identifier}.jsonl").write_text(json.dumps(old) + "\n", encoding="utf-8")
    assert history.page(identifier)["saved"] is True
    assert [row for row in history.list() if row["id"] == identifier and "agent" not in row and not row.get("unreadable")]


@pytest.mark.parametrize("bad", ["Not An Id", "../x", "", 7, ["a"], "-x", "a" * 40])
def test_a_malformed_agent_is_ignored_on_write_and_on_read(tmp_path, bad):
    history = AcpHistory(tmp_path)
    written, read = "4" * 32, "5" * 32
    history.create(written, "sample-area", "office/area", bad)
    assert "agent" not in json.loads((history.folder / f"{written}.jsonl").read_text(encoding="utf-8").splitlines()[0])
    header = {"schema": "maf.acp-history/1", "id": read, "bundle": "sample-area", "scope": "office/area",
              "office": "office", "area": "area", "started_at": "2026-11-20T10:00:00+00:00", "agent": bad}
    (history.folder / f"{read}.jsonl").write_text(json.dumps(header) + "\n", encoding="utf-8")
    rows = {row["id"]: row for row in history.list()}
    assert "agent" not in rows[read] and rows[read]["bundle"] == "sample-area"
    assert history.page(read)["saved"] is True


def test_should_keep_history_in_the_four_cases_of_acp_t07():
    from multiagent.services.acp_history import should_keep_history

    class Offices:
        def __init__(self, kind):
            self.kind = kind

        def area_class(self, bundle):
            return self.kind

    ordinary, sensitive = Offices("non_sensitive"), Offices("sensitive")
    assert should_keep_history(sensitive, "b", None, None) is False             # no choice, no consent: not saved
    assert should_keep_history(ordinary, "b", None, None) is True               # the default of an ordinary area stays
    assert should_keep_history(sensitive, "b", {"allow_write": False, "keep_history": True}, None) is True   # the consent says so
    assert should_keep_history(sensitive, "b", {"allow_write": False}, None) is False
    assert should_keep_history(sensitive, "b", None, True) is True               # a choice without consent
    assert should_keep_history(ordinary, "b", None, False) is False
    assert should_keep_history(ordinary, "b", {"allow_write": True, "keep_history": False}, True) is True   # the separate choice wins
    assert should_keep_history(sensitive, "b", {"allow_write": True, "keep_history": True}, False) is False


@pytest.mark.parametrize("kind, choice, saved", [("sensitive", True, True), ("non_sensitive", False, False)])
def test_start_reads_the_history_choice_saved_apart_and_it_opens_no_permission(tmp_path, kind, choice, saved):
    """ACP-T07: no consent entry, so the session has no scope and rejects every ask, yet the separate choice decides the history."""
    import time

    from test_acp_session import build
    from multiagent.executors.transport import AgentEvent, PermissionAsk

    services, _ = build(tmp_path)
    sinks = []

    class Capturing:
        def __init__(self, executable):
            pass

        def open_session(self, request, sink):
            sinks.append(sink)

            class Session:
                def prompt(self, text):
                    sink.on_event(AgentEvent("message", data={"text": text}))
                    sink.on_event(AgentEvent("end_turn", data={"stop_reason": "end_turn"}))

                def cancel(self):
                    return True

                def close(self):
                    return None

            return Session()

    try:
        services.offices.area_class = lambda bundle: kind
        services.gui_settings.set_acp_history_preference("office/area", choice)
        assert services.gui_settings.acp_consent("office/area") is None
        services.runs.acp.transport_factory = Capturing
        identifier = services.runs.acp.start("office-area", "hello")["id"]
        for _ in range(3000):
            if not services.runs.acp.page(identifier)["active"]:
                break
            time.sleep(0.01)
        else:
            raise AssertionError("the turn did not finish")
        page = services.runs.acp.history.page(identifier)
        if saved:
            assert [item["kind"] for item in page["events"]] == ["prompt", "message", "end_turn"]
            assert page["incomplete"] is False
        else:
            assert page is None
        sink = sinks[0]
        assert sink.acp_consent.scope_id == "" and sink.acp_consent.allow_write is False
        for tool in ("think", "read", "write"):
            assert sink.on_permission(PermissionAsk(tool, None, ("allow_once", "reject_once"))) == "reject_once"
        assert services.gui_settings.acp_consent("office/area") is None
    finally:
        services.runs.close()
