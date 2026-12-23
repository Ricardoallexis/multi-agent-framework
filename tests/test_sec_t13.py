# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T13: what starts a line is found in text that travels as JSON, at every way out.

SEC-T12 taught the secret gate to read a text again with its JSON escapes as spaces. These are the other ways out that
screen text: the egress policy of a model call, the artifacts given to an MCP client and the files of an office
package. Every value is synthetic and the keys are put together from pieces.
"""
from __future__ import annotations

import json
import random
import time
from dataclasses import replace

import pytest

from cmp_harness import get, make_system
from multiagent import egress_guard
from multiagent.call_guards import GuardEnvironment, Pause, Stop, build_call_guards
from multiagent.contracts import SocialPostRequest
from multiagent.egress_guard import (EVENT_APPROVED, EVENT_RELEASED, EgressGuard, approval_from_pause, findings,
                                     redact)
from multiagent.offices.package_checks import check_files
from multiagent.secret_gate import SECRET_TYPES, SecretGuard, scan_text
from test_office_export import world  # noqa: F401  (a fixture)
from test_office_export_chat import _world
from test_sec_t12 import AWS, KEYS, as_json
from test_secret_gate import STATE, _call

PERSONAL = {
    "email": ("ana" + "@example.test", "email"),
    "phone": ("555 123 4567", "phone"),
    "phone_abroad": ("+34 612 345 678", "phone"),
    "document": ("123-45-6789", "document"),
    "document_letters": ("ABCD010101XYZ", "document"),
    "iban": ("ES91" + "21000418450200051332", "financial"),
    "card": ("4111 1111 " + "1111 1111", "financial"),
}
VALUES = {**KEYS, **PERSONAL}
LEADS = ("", "hola\n", "hola\r\n", "hola\t", "hola\b", "hola\f", "\u201chola\u201d\u2014")


def proceeds(verdict):
    return not isinstance(verdict, (Pause, Stop))


# ---------- the shared reading ----------
@pytest.mark.parametrize("times", (1, 2))
@pytest.mark.parametrize("lead", LEADS)
@pytest.mark.parametrize("name", VALUES)
def test_every_kind_is_found_after_every_escape_and_covered_whole(name, lead, times):
    value, kind = VALUES[name]
    text = as_json(f"{lead}{value} end", times)

    matches = egress_guard.outbound_findings(text, include_entropy=True)

    assert [match[2] for match in matches] == [kind]
    clean = redact(text, matches)
    for _ in range(times):                                          # what is left is still JSON, at every level
        clean = json.loads(clean)["p"]
    assert value not in clean and clean.startswith(lead.rstrip("\n\r\t\b\f\u2014")) and clean.endswith("] end")


def test_only_the_kinds_asked_for_come_back_and_entropy_stays_optional():
    text = as_json("hola\n" + PERSONAL["phone"][0] + "\n" + KEYS["long_token"][0])
    read = egress_guard.outbound_findings
    assert [kind for *_, kind in read(text)] == ["phone"]
    assert [kind for *_, kind in read(text, include_entropy=True)] == ["phone", "long_token"]
    assert [kind for *_, kind in read(text, include_entropy=True, kinds={"phone"})] == ["phone"]
    assert [kind for *_, kind in read(text, include_entropy=True, kinds={"long_token"})] == ["long_token"]


def test_nothing_that_was_found_is_lost_in_twenty_thousand_random_texts():
    rng = random.Random(20261222)
    pieces = [value for value, _ in VALUES.values()] + [
        "\n", "\r\n", "\t", "\b", "\\", "\\n", "\\\"", "\\u00f1", "\\u000a", "\\u20", '"', "/", " ", ".", "-", ":", "@",
        "=", "n", "u", "hola", "C:\\new\\", "https://example.test/a/", "a1" * 16, "a1" * 32, "sha256=", "blob:sha256:",
        "123e4567-e89b-12d3-a456-426614174000", "5551234567", "\u00f1", "+", "Fake0123"]
    for _ in range(20_000):
        text = "".join(rng.choices(pieces, k=rng.randint(1, 9)))
        for _ in range(rng.choice((0, 1, 1, 2))):
            text = json.dumps({"p": text}, ensure_ascii=rng.random() < 0.5)
        before = findings(text, include_entropy=True)
        now = egress_guard.outbound_findings(text, include_entropy=True)
        assert all(any(first <= start and end <= last for first, last, _ in now) for start, end, _ in before), text
        assert all(one[1] <= two[0] for one, two in zip(now, now[1:])), text
        view = egress_guard.without_escapes(text)                   # the short way to the numbers misses none of them
        assert all(any(first <= m.start() and m.end() <= last for first, last, _ in now)
                   for _, pattern in egress_guard._PATTERNS for m in pattern.finditer(view)), text
        assert bool(now) >= bool(scan_text(text)), text             # a block policy stops all that the gate leaves to it


@pytest.mark.parametrize("text", [
    r"C:\new\table\readme.txt", r"C:\bin\feature\notes\2026\report_2026-12-22.txt", r"\\server\new\table\readme",
    "123e4567-e89b-12d3-a456-426614174000", "a1" * 32, "sha256=" + "a1" * 32, "blob:sha256:" + "a1" * 32,
    "2026-12-22T18:22:05.123456+00:00", "2026-12-22 18:22", "1.25.3", "$1,234,567.89", "3.14159",
    "caf\u00e9\u2014ma\u00f1ana\tsi\n",
])
def test_paths_dates_ids_and_amounts_at_the_start_of_a_line_are_not_findings(text):
    for sent in (as_json(f"hola\n{text}\n"), as_json(text), as_json(text, 2)):
        assert egress_guard.outbound_findings(sent, include_entropy=True) == []


def test_a_text_of_one_megabyte_is_read_in_a_bounded_time():
    text = as_json("A line of plain words, with nothing in it to hide.\n" * 20_000)

    def best(read):
        times = []
        for _ in range(3):
            began = time.perf_counter()
            read(text, include_entropy=True)
            times.append(time.perf_counter() - began)
        return min(times)

    assert best(egress_guard.outbound_findings) < 3 * best(findings)      # measured under 2; the rest is a busy machine


# ---------- a model call with an egress policy, through a real run ----------
def begin(tmp_path, policy, text):
    system = make_system(tmp_path)
    system.settings.egress_default = policy
    system.catalog.models["local_default"] = replace(system.catalog.models["local_default"], tier="cloud")
    run = system.run_service.create_social_post(SocialPostRequest(
        project_name="synthetic", objective="Write a sample", topic=as_json(text)))
    system.worker.process_once()
    return system, run["id"]


@pytest.mark.parametrize("name", PERSONAL)
def test_a_block_policy_stops_personal_data_at_the_start_of_a_line(tmp_path, name):
    value, kind = PERSONAL[name]
    system, run_id = begin(tmp_path, "block", f"hola\n{value}")
    run = get(system, run_id)
    assert run["status"] == "failed" and not system.ollama.prompts
    (blocked,) = [event["payload"] for event in run["events"] if event["event_type"] == "egress_blocked"]
    assert kind in blocked["findings"] and value not in repr(run["events"])


@pytest.mark.parametrize("name", PERSONAL)
def test_a_redact_policy_covers_personal_data_and_leaves_the_json_readable(tmp_path, name):
    value, kind = PERSONAL[name]
    system, _ = begin(tmp_path, "redact", f"hola\n{value} end")
    assert system.ollama.prompts and all(value not in prompt for prompt in system.ollama.prompts)
    assert '{"p": "hola[REDACTED:' + kind in system.ollama.prompts[0].replace("\\n", "").replace("\\", "")

    sent = []
    guard = EgressGuard({"action": "redact"})
    assert proceeds(guard.check(_call(as_json(f"hola\n{value} end")).with_fields(replace_outgoing=sent.append), STATE))
    assert value not in sent[0] and json.loads(sent[0])["p"].endswith(f"[REDACTED:{kind}:1] end")


def test_an_escalate_policy_asks_once_for_personal_data_at_the_start_of_a_line(tmp_path):
    value = PERSONAL["phone"][0]
    system, run_id = begin(tmp_path, "escalate", f"hola\n{value}")
    held = get(system, run_id)
    assert held["waiting_reason"] == "egress_review" and not system.ollama.prompts
    assert value not in repr([event for event in held["events"] if event["event_type"] == "call_paused"])
    system.run_service.approve(run_id, by="tester", channel="cli")
    system.worker.process_once()
    assert len(system.ollama.prompts) == 1 and value in system.ollama.prompts[0]
    assert [event["event_type"] for event in get(system, run_id)["events"]].count("egress_released") == 1


def test_one_approval_lets_the_same_text_go_once():
    emitted = []
    guard = EgressGuard({"action": "escalate"}, emit=lambda kind, payload: emitted.append((kind, payload)),
                        secret_guarded=True)
    call = _call(as_json("hola\n" + PERSONAL["document"][0]))
    paused = guard.check(call, {"events": []})
    assert isinstance(paused, Pause) and paused.request["findings"] == {"document": 1}
    assert guard.check(call, {"events": []}).request == paused.request
    approval = approval_from_pause({"step_id": call.step_id, "attempt": call.attempt, "model_id": call.model_id,
                                    "request": paused.request}, approval_id="one", by="human", channel="gui")
    events = [{"event_type": EVENT_APPROVED, "payload": approval}]
    assert proceeds(guard.check(call, {"events": events}))
    assert [kind for kind, _ in emitted] == [EVENT_RELEASED]
    events.append({"event_type": EVENT_RELEASED, "payload": emitted[0][1]})
    assert isinstance(guard.check(call, {"events": events}), Pause)


def test_personal_data_next_to_an_approved_secret_is_still_reviewed():
    chain = GuardEnvironment(egress={"action": "escalate"})
    text = as_json(f"hola\n{AWS}\n" + PERSONAL["phone"][0])
    assert build_call_guards(chain).check(_call(text), STATE).guard == "secret"
    verdict = EgressGuard({"action": "escalate"}, secret_guarded=True).check(_call(text), STATE)
    assert isinstance(verdict, Pause) and verdict.request["findings"] == {"phone": 1}


@pytest.mark.parametrize("name", KEYS)
@pytest.mark.parametrize("action", ("block", "redact", "escalate"))
def test_a_local_model_with_include_local_is_screened_for_keys_too(action, name):
    key, kind = KEYS[name]
    sent = []
    chain = build_call_guards(GuardEnvironment(egress={"action": action, "include_local": True}))
    verdict = chain.check(_call(as_json(f"hola\n{key} end"), "local").with_fields(replace_outgoing=sent.append), STATE)
    if action == "redact":
        assert proceeds(verdict) and json.loads(sent[0])["p"] in (f"hola[REDACTED:{kind}:1] end",
                                                                  f"hola\n[REDACTED:{kind}:1] end")
    else:
        assert verdict.guard == "egress" and isinstance(verdict, Stop if action == "block" else Pause)


# ---------- the secret gate next to the egress policy ----------
@pytest.mark.parametrize("name", KEYS)
def test_a_block_policy_refuses_a_key_and_records_it(name):
    emitted = []
    chain = build_call_guards(GuardEnvironment(egress={"action": "block"},
                                               emit=lambda kind, payload: emitted.append((kind, payload))))
    verdict = chain.check(_call(as_json(f"hola\n{KEYS[name][0]}")), STATE)
    assert isinstance(verdict, Stop) and verdict.code == "egress_blocked" and verdict.guard == "egress"
    assert [kind for kind, _ in emitted] == ["egress_blocked"] and KEYS[name][0] not in repr((verdict, emitted))


@pytest.mark.parametrize("name", KEYS)
def test_with_redact_the_key_does_not_leave_even_after_the_click(name):
    key, kind = KEYS[name]
    sent = []

    class Approved:
        def consume(self, approval_id, **_):
            return approval_id == "yes"

    text = as_json(f"hola\n{key} end")
    environment = GuardEnvironment(egress={"action": "redact"}, secret_approvals=Approved(), secret_approval_id="yes")
    call = _call(text).with_fields(replace_outgoing=sent.append)
    assert proceeds(build_call_guards(environment).check(call, STATE))
    clean = json.loads(sent[0])["p"]
    assert key not in clean and clean.endswith(f"[REDACTED:{kind}:1] end")
    assert isinstance(SecretGuard(egress={"action": "redact"}).check(_call(text), STATE), Stop)     # cannot redact


# ---------- the artifacts given to an MCP client ----------
@pytest.mark.parametrize("policy", ("redact", "block", "escalate"))
@pytest.mark.parametrize("name", [*VALUES, "id"])
def test_an_artifact_never_gives_a_client_what_starts_a_line(tmp_path, monkeypatch, name, policy):
    pytest.importorskip("mcp", reason="the optional extra 'mcp' is not installed")
    import test_mcp_server as mcp

    value = VALUES[name][0] if name != "id" else "9f3b" * 8
    settings = mcp.Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                            gemini_api_key="", openai_api_key="", openai_enabled=False)
    services = mcp.ApplicationServices.create(settings, bundles={"team": mcp.BUNDLE}, dry_run=True)
    try:
        item = mcp.read_artifact_text(services, monkeypatch, policy, {"note": f"hola\n{value} end", "ok": "fine"})
    finally:
        services.runs.close()
    assert json.dumps(value)[1:-1] not in item["content"]
    if policy == "redact":
        assert "REDACTED" in item["content"] and "withheld" not in item and '"ok":"fine"' in item["content"]
    else:
        assert item["withheld"] == "egress_policy"


def test_the_ids_of_an_artifact_still_pass_at_the_start_of_a_line():
    pytest.importorskip("mcp", reason="the optional extra 'mcp' is not installed")
    from multiagent.interop.mcp_server import _screen

    run_id, digest = "9f3b" * 8, "a1" * 32
    assert _screen(json.dumps({"run_id": run_id, "note": f"hola\n{run_id}\n{digest}"}), None) == []
    ((start, end, kind),) = _screen(json.dumps({"note": f"hola\n{run_id}"}), None)
    assert (start, end, kind) == (16, 48, "long_token")


# ---------- the files of an office package ----------
@pytest.mark.parametrize("name", VALUES)
def test_a_json_file_of_a_package_is_checked_and_redacted(name):
    value, kind = VALUES[name]
    source = json.dumps({"a": 1, "p": f"hola\n{value} end"}, indent=1)
    checked = check_files({"areas/a/samples/x.json": source.encode("utf-8")})
    assert checked.found == [{"path": "areas/a/samples/x.json", "line": 3, "type": kind}]
    assert value not in json.loads(checked.redacted["areas/a/samples/x.json"])["p"]


@pytest.mark.parametrize("name", ("aws", "phone"))
def test_an_export_with_it_in_a_json_sample_is_held(world, monkeypatch, name):  # noqa: F811
    services, package = _world(world, monkeypatch)
    value, kind = VALUES[name]
    (package / "samples" / "x.json").write_text(as_json(f"hola\n{value}"), encoding="utf-8")
    version = services.offices.export("demo", _source=True)["version"]
    preview = services.office_package_chat.preview("demo", version=version)
    assert preview["blocked"]
    assert preview["findings"] == [{"path": "areas/reception/samples/x.json", "line": 1, "type": kind}]
    if name == "phone":                             # a plain export goes out, with its warning
        (warning,) = [item for item in services.offices.export("demo")["warnings"]
                      if item["code"] == "export_personal_data_found"]
        assert warning["found"] == preview["findings"]


@pytest.mark.parametrize("text", [
    "git clone https://oauth2:" + "G1h2I3j4" * 4 + "@git.example.com/team/repo.git",
    "https://user:ghp_" + "a1B2" * 9 + "@git.example.com/team/repo",
    "first line\nhttps://user:ghp_" + "a1B2" * 9 + "@git.example.com/team/repo",
])
@pytest.mark.parametrize("dump", [str, json.dumps])
def test_a_key_in_the_user_part_of_an_address_is_a_secret_and_not_an_email(text, dump):
    sent = dump(text)
    found = scan_text(sent)
    assert found and {kind for *_, kind in found} <= SECRET_TYPES
    whole = egress_guard.outbound_findings(sent, include_entropy=True)
    assert [kind for *_, kind in whole] == [kind for *_, kind in found]


def test_an_ordinary_address_is_still_personal_data_and_no_secret():
    text = json.dumps("write to\nana.maria+news@example.com")
    assert scan_text(text) == []
    assert [kind for *_, kind in egress_guard.outbound_findings(text, include_entropy=True)] == ["email"]
