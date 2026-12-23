# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T12: a key at the start of a line is found in text that travels as JSON.

JSON writes a line break as a backslash and an ``n``; that letter stuck to the key hid it from the gate. No real
application is started: the launches use the fake programs of ``test_executor_secret_gate``. Every key is synthetic and
is put together from pieces, so that no check of the repository takes it for a real one.
"""
from __future__ import annotations

import json
import time

import pytest

from multiagent.call_guards import GuardEnvironment, Pause, Stop, build_call_guards
from multiagent.egress_guard import findings, redact
from multiagent.functions import failure_detail
from multiagent.secret_gate import SECRET_TYPES, SecretGuard, masked_sample, scan_text
from multiagent.services.envelopes import secret_types_in
from test_executor_secret_gate import (EXECUTOR_IDS, TID, approvals, everything, gui, held_approval, launches,
                                       make_task, run)
from test_secret_gate import STATE, _call

AWS = "AKIA" + "FAKE0123456789AB"
KEYS = {
    "aws": (AWS, "secret_key"),
    "github": ("ghp" + "_" + "FAKEfake0123456789FAKEfake012345", "secret_key"),
    "github_pat": ("github" + "_pat_" + "FAKEfake0123456789FAKE", "secret_key"),
    "openai": ("sk" + "-" + "FAKEfake0123456789FAKEfake", "secret_key"),
    "stripe": ("sk" + "_live_" + "FAKEfake0123456789", "secret_key"),
    "google": ("AI" + "za" + "FAKEfake0123456789FAKE", "secret_key"),
    "slack": ("xox" + "b-" + "FAKE0123456789-FAKEfake", "secret_key"),
    "password": ("pass" + "word=" + "FAKEvalue", "secret_key"),
    "bearer": ("Bea" + "rer " + "FAKEfake0123456789FAKE", "bearer"),
    "basic": ("Authori" + "zation: Basic " + "RkFLRTpmYWtlZmFrZQ", "bearer"),
    "jwt": ("ey" + "JGQUtFZmFrZQ.ey" + "JGQUtFZmFrZQ.RkFLRWZha2U", "bearer"),
    "private_key": ("-----BEGIN PRIVATE" + " KEY-----\nFAKE\n-----END PRIVATE" + " KEY-----", "private_key"),
    "long_token": ("Fake0123" * 5, "long_token"),
}


def as_json(text, times=1, **options):
    for _ in range(times):
        text = json.dumps({"p": text}, **options)
    return text


def before(text):
    """What the gate found before this card."""
    return [match for match in findings(text, include_entropy=True) if match[2] in SECRET_TYPES]


# ---------- 1: a real launch through the service ----------
@pytest.mark.parametrize("executor_id", EXECUTOR_IDS)
def test_a_key_at_the_start_of_a_line_holds_the_launch_until_one_click(gui, executor_id):
    services = gui.services
    make_task(gui, TID, f"hola\n{AWS}")

    out = run(gui, TID, executor_id)

    assert out["outcome"] == "secret_review_required" and launches(gui, executor_id) == []
    (item,) = approvals(services)
    assert item["state"] == "pending" and item["secret_types"] == ["secret_key"]
    approval_id, _ = held_approval(services, TID)
    assert approval_id == item["id"]

    run(gui, TID, executor_id)                      # 4: the same text again asks for the same approval
    assert [each["id"] for each in approvals(services)] == [approval_id] and launches(gui, executor_id) == []

    services.user_approvals.decide(approval_id, "approve")
    (resumed,) = services.executors.resume_met(task_id=TID)["resumed"]
    assert resumed["outcome"] == "submitted" and len(launches(gui, executor_id)) == 1
    assert services.user_approvals.peek(approval_id)["state"] == "consumed"
    assert services.executors.resume_met(task_id=TID)["resumed"] == [] and len(launches(gui, executor_id)) == 1
    assert len(approvals(services)) == 1 and AWS not in everything(services, out)


# ---------- 2: every kind of key, after every break ----------
@pytest.mark.parametrize("times", (1, 2))
@pytest.mark.parametrize("lead", ("", "hola\n", "hola\r\n", "hola\t", "hola\b", "hola\f", "hola\x0b", "\u201chola\u201d\u2014"))
@pytest.mark.parametrize("name", KEYS)
def test_every_kind_is_found_after_every_escape_and_covered_whole(name, lead, times):
    key, kind = KEYS[name]
    text = as_json(f"{lead}{key} end", times)

    matches = scan_text(text)

    assert [match[2] for match in matches] == [kind]
    start, end, _ = matches[0]
    written = key
    for _ in range(times):
        written = json.dumps(written)[1:-1]
    assert written in text[start:end]                               # the span covers the whole key in the original text
    clean = json.loads(redact(text, matches))["p"]                  # and what is left is still JSON
    for _ in range(times - 1):
        clean = json.loads(clean)["p"]
    assert key not in clean and clean.endswith("] end")
    assert written not in masked_sample(text, matches)


def test_an_escaped_slash_also_ends_a_word():
    assert [kind for _, _, kind in scan_text('{"p": "a\\/' + AWS + '"}')] == ["secret_key"]
    assert [kind for _, _, kind in scan_text('{"p": "a\\u000A' + AWS + '"}')] == ["secret_key"]


def test_a_token_on_the_line_after_a_url_is_found():
    token = KEYS["long_token"][0]
    text = as_json(f"https://example.test/a\n{token}")
    ((start, end, kind),) = scan_text(text)
    assert kind == "long_token" and token in text[start:end]


# ---------- never less than before ----------
def test_text_without_escapes_reads_exactly_as_before():
    for key, _ in KEYS.values():
        for text in (key, f"hola\n{key} end", f"C:\\Users\\{key}", f"{key}\n{key}"):
            assert scan_text(text) == before(text)
    assert scan_text("") == [] and scan_text("\\") == []


def test_whatever_was_found_stays_found_and_no_span_overlaps_another():
    keys = [key for key, _ in KEYS.values()]
    for text in ("\n".join(keys), " \t".join(keys), "x\\n".join(keys), "\\".join(keys), '\\"'.join(keys)):
        for sent in (text, as_json(text), as_json(text, 2), as_json(text, ensure_ascii=False)):
            now = scan_text(sent)
            for start, end, _ in before(sent):
                assert any(first <= start and end <= last for first, last, _ in now)
            assert all(one[1] <= two[0] for one, two in zip(now, now[1:]))


# ---------- 3: false alarms ----------
@pytest.mark.parametrize("text", [
    r"C:\new\table\readme.txt", r"C:\bin\feature\notes\reports\backup_2026\file.txt", r"\\server\new\table\readme",
    "123e4567-e89b-12d3-a456-426614174000", "a1" * 32, "sha256=" + "a1" * 32, "blob:sha256:" + "a1" * 32,
    'call({"pass' + 'word": None, "api_' + 'key": value})', "caf\u00e9\u2014ma\u00f1ana\tsi\n",
])
def test_paths_ids_and_quoted_names_are_not_secrets(text):
    for sent in (text, as_json(text), as_json(f"hola\n{text}\n"), as_json(text, 2)):
        assert scan_text(sent) == before(sent) == []


# ---------- 4: one approval for one text ----------
def test_the_result_is_the_same_every_time():
    text = as_json("hola\n" + "\n".join(key for key, _ in KEYS.values()))
    assert scan_text(text) == scan_text(text) != []


# ---------- 5: time ----------
def test_a_text_of_one_megabyte_is_read_in_a_bounded_time():
    text = as_json("A line of plain words, with nothing in it to hide.\n" * 20_000)
    assert len(text) > 1_000_000

    def best(read):
        times = []
        for _ in range(3):
            began = time.perf_counter()
            read(text)
            times.append(time.perf_counter() - began)
        return min(times)

    assert best(scan_text) < 3 * best(before)       # measured near 1.5 times; the rest is room for a busy machine
    began = time.perf_counter()
    assert scan_text("\\" * 200_000) == []          # a run of backslashes is read once, not once per backslash
    assert time.perf_counter() - began < 5


# ---------- the callers that use the spans on the original text ----------
def test_the_detail_of_a_failed_function_covers_the_key():
    detail = failure_detail(ValueError(as_json(f"hola\n{AWS} end")))
    assert AWS not in detail and detail == 'ValueError: {"p": "hola\\n[REDACTED:secret_key:1] end"}'


def test_an_export_names_the_line_of_the_key():
    from multiagent.offices.export import _text_findings      # it only imports once the services are loaded

    content = '{\n "a": 1,\n "p": "hola\\n' + AWS + '"\n}\n'
    assert _text_findings({"areas/a/samples/x.json": content.encode("utf-8")}) == [
        {"path": "areas/a/samples/x.json", "line": 3, "type": "secret_key"}]


def test_a_rejected_result_with_the_key_is_not_kept():
    assert secret_types_in(as_json(f"hola\n{AWS}"), ()) == ["secret_key"]


# ---------- the model gate next to the egress policy ----------
def test_the_model_gate_asks_for_a_key_at_the_start_of_a_line():
    verdict = SecretGuard().check(_call(as_json(f"hola\n{AWS}")), STATE)
    assert isinstance(verdict, Pause) and verdict.request["secret_types"] == ["secret_key"]
    assert AWS not in repr(verdict.request)


@pytest.mark.parametrize("text", (f"hola\n{AWS}", f"someone@example.test\n{AWS}"))
def test_a_block_policy_also_blocks_what_the_egress_guard_does_not_read(text):
    verdict = build_call_guards(GuardEnvironment(egress={"action": "block"})).check(_call(as_json(text)), STATE)
    assert isinstance(verdict, Stop) and verdict.code == "egress_blocked"
    assert AWS not in repr(verdict)


@pytest.mark.parametrize("text", (f"hola\n{AWS}", f"someone@example.test\n{AWS}"))
def test_a_redact_policy_asks_for_what_the_egress_guard_would_leave(text):
    sent = []
    chain = build_call_guards(GuardEnvironment(egress={"action": "redact"}))
    verdict = chain.check(_call(as_json(text)).with_fields(replace_outgoing=sent.append), STATE)
    assert isinstance(verdict, Pause) and verdict.waiting_reason == "secret_review" and sent == []
    # What the egress guard does read is still redacted there, without a question.
    verdict = chain.check(_call(f"hola\n{AWS}").with_fields(replace_outgoing=sent.append), STATE)
    assert not isinstance(verdict, (Pause, Stop)) and AWS not in sent[0]
