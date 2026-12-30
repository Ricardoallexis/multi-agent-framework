# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Pure task and result envelopes v1 (ORQ-T24)."""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

from multiagent.tasks.envelopes import (
    MAX_RESULT_BYTES,
    OPTIONAL_TASK_ENVELOPE_FIELDS,
    OPTIONAL_TASK_RESULT_FIELDS,
    TASK_ENVELOPE_FIELDS,
    TASK_ENVELOPE_SCHEMA,
    TASK_RESULT_FIELDS,
    TASK_RESULT_SCHEMA,
    EnvelopeError,
    blob_ref,
    build_task_envelope,
    classification_envelope_sha256,
    canonical_json,
    envelope_sha256,
    parse_reference,
    patch_sha256,
    result_key,
    result_ref,
    same_result,
    split_overlong_texts,
    task_envelope_sha256,
    unchanged_envelope,
    validate_reference,
    validate_task_envelope,
    validate_task_result,
)

SHA = "4de80d71" + "0" * 52 + "b9df"
RULES = "6c621d1a" + "1" * 52 + "1bb0"


def envelope(**changes):
    fields = {
        "task_id": "G5-T02", "group_id": "G5", "revision": 7, "attempt": 1, "assignee": "agent:a",
        "status": "ready",
        "objective": "Implement the retry policy for failed model calls. Keep the public API unchanged.",
        "depends_on": [{"task_id": "G5-T01", "requires": "accepted", "status": "accepted",
                        "result_ref": "result://G5-T01/1"}],
        "artifact_refs": [f"blob:sha256:{SHA}"],
        "context_refs": ["doc://docs/ARCHITECTURE.md#model-router@2263537", f"rules@sha256:{RULES}"],
        "file_scope": ["multiagent/model_router.py", "tests/test_model_router.py"],
        "constraints": ["no push"], "gate": ["tests"], "base_commit": "2263537", "events_after": 212,
    }
    fields.update(changes)
    return build_task_envelope(**fields)


def result(**changes):
    data = {
        "base_commit": "2263537",
        "patch": {"blob": f"sha256:{SHA}", "files": ["multiagent/model_router.py"]},
        "summary": "Added the retry policy with a cap of three attempts.",
        "decisions": ["Retry only on transient errors"],
        "tests_not_run": ["pytest"],
        "requests": [{"to": "user", "what": "apply the patch"}],
    }
    data.update(changes)
    return data


def submit(data, **key):
    return validate_task_result(data, **{"task_id": "G5-T01", "attempt": 1, "agent": "agent:b", **key})


# -------- references --------
@pytest.mark.parametrize(("text", "scheme", "attrs"), [
    ("result://G5-T01/3", "result", {"task_id": "G5-T01", "attempt": 3}),
    (f"blob:sha256:{SHA}", "blob", {"sha256": SHA}),
    ("doc://docs/TASKS.md", "doc", {"path": "docs/TASKS.md", "anchor": None, "commit": None}),
    ("doc://docs/TASKS.md#gates@90fb692", "doc", {"path": "docs/TASKS.md", "anchor": "gates", "commit": "90fb692"}),
    ("doc://README.md@" + "a" * 40, "doc", {"path": "README.md", "commit": "a" * 40}),
    ("report://2026-10-09_0430", "report", {"report_id": "2026-10-09_0430"}),
    ("report://foo..bar", "report", {"report_id": "foo..bar"}),
    (f"rules@sha256:{RULES}", "rules", {"sha256": RULES}),
])
def test_valid_references_parse_into_their_parts(text, scheme, attrs):
    ref = parse_reference(text)
    assert ref.text == text and ref.scheme == scheme
    assert ref.resolvable is (scheme in ("result", "blob", "report"))
    for name, value in attrs.items():
        assert getattr(ref, name) == value


@pytest.mark.parametrize("text", [
    "", "x" * 201, 42, None,
    "result://G5-T01/0", "result://G5-T01/x", "result://G5-T01", "result:///1", "result://G5 T01/1",
    "blob:sha256:" + "A" * 64, "blob:sha256:abc", "blob:md5:" + "0" * 64, "blob:" + "0" * 64,
    "rules@sha1:" + "0" * 64,
    "doc:///etc/passwd", "doc://C:/Users/x/secret.txt", "doc://docs/../.env", "doc://docs\\TASKS.md",
    "doc://docs//TASKS.md", "doc://docs/TASKS.md@HEAD", "doc://docs/TASKS.md#a b",
    "report://", "report://user:secret@host", "report://a/b", "report://..",
    "report:///x", "report://C:/x",
    "file:///etc/passwd", "http://user:pass@example.com/x", "https://example.com", "ftp://x",
    "doc://docs/TASKS.md\n", "result://G5-T01/1\x00",
])
def test_invalid_references_are_rejected(text):
    with pytest.raises(EnvelopeError) as raised:
        parse_reference(text, field="ref")
    assert raised.value.field == "ref"


def test_reference_helpers_and_scheme_filter():
    assert result_ref("G5-T01", 2) == "result://G5-T01/2"
    assert blob_ref(SHA) == blob_ref(f"sha256:{SHA}") == f"blob:sha256:{SHA}"
    assert validate_reference(f"blob:sha256:{SHA}", schemes=("blob",)) == f"blob:sha256:{SHA}"
    with pytest.raises(EnvelopeError, match="must use blob"):
        validate_reference("doc://README.md", schemes=("blob",))
    with pytest.raises(EnvelopeError):
        result_ref("G5-T01", 0)


# -------- canonical JSON --------
def test_canonical_json_sorts_keys_and_hash_ignores_key_order():
    assert canonical_json({"b": 1, "a": "é"}) == '{"a":"é","b":1}'.encode()
    assert envelope_sha256({"a": 1, "b": [1, 2]}) == envelope_sha256({"b": [1, 2], "a": 1})
    assert envelope_sha256({"a": 1}) != envelope_sha256({"a": 2})
    with pytest.raises(ValueError):
        canonical_json({"a": float("nan")})


# -------- task envelope --------
def test_task_envelope_has_exactly_the_contract_fields_in_order():
    env = envelope()
    assert tuple(env) == TASK_ENVELOPE_FIELDS
    assert env["schema"] == TASK_ENVELOPE_SCHEMA
    assert env["gate"] == ["command:test"]          # alias normalized as ORQ-2 does
    assert env["depends_on"][0]["result_ref"] == "result://G5-T01/1"
    assert len(canonical_json(env)) < 1200


def test_task_envelope_data_class_is_optional_and_leaves_a_legacy_envelope_untouched():
    legacy = envelope()
    assert "data_class" not in legacy and OPTIONAL_TASK_ENVELOPE_FIELDS == ("data_class", "review_feedback", "previous_chat")
    classified = envelope(data_class="restricted")
    assert tuple(classified) == (*TASK_ENVELOPE_FIELDS, "data_class") and classified["data_class"] == "restricted"
    # A legacy envelope keeps its hash; a classified one reads back as it was written; the scope hash ignores the class.
    assert validate_task_envelope(legacy) == legacy and validate_task_envelope(classified) == classified
    assert classification_envelope_sha256(classified) == envelope_sha256(legacy) == classification_envelope_sha256(legacy)
    assert task_envelope_sha256(classified) != task_envelope_sha256(legacy)
    for bad in ("Restricted", "re stricted", "", 5):
        with pytest.raises(EnvelopeError) as raised:
            validate_task_envelope(dict(legacy, data_class=bad))
        assert raised.value.field == "data_class"


def feedback(**changes):
    data = {"comment": "Rename the helper.", "cause": "Keep the public API.",
            "result_refs": [{"task_id": "G5-T03", "attempt": 1, "result_ref": "result://G5-T03/1"}]}
    data.update(changes)
    return data


def test_review_feedback_is_optional_and_a_first_attempt_keeps_its_bytes():
    legacy = envelope()
    assert "review_feedback" not in legacy and b"review_feedback" not in canonical_json(legacy)
    assert envelope(review_feedback=None) == legacy
    assert canonical_json(envelope(review_feedback=None)) == canonical_json(legacy)
    retried = envelope(attempt=2, review_feedback=feedback())
    assert tuple(retried) == (*TASK_ENVELOPE_FIELDS, "review_feedback")
    assert retried["review_feedback"] == feedback()
    assert validate_task_envelope(retried) == retried                      # reads back as it was written
    both = envelope(attempt=2, data_class="restricted", review_feedback=feedback())
    assert tuple(both) == (*TASK_ENVELOPE_FIELDS, "data_class", "review_feedback")
    # The feedback is part of what the task says: it moves the envelope hash and the hash a classification is scoped to.
    assert task_envelope_sha256(retried) != task_envelope_sha256(envelope(attempt=2))
    assert classification_envelope_sha256(both) == envelope_sha256(retried)


def test_review_feedback_keeps_long_texts_whole_and_normalizes_its_shape():
    comment, cause = "c" * 500, "d" * 320
    shaped = envelope(attempt=2, review_feedback={"comment": f" {comment} ", "cause": cause, "extra": "dropped"})
    assert shaped["review_feedback"] == {"comment": comment, "cause": cause, "result_refs": []}
    only_refs = envelope(attempt=2, review_feedback={"result_refs": feedback()["result_refs"] * 2})
    assert only_refs["review_feedback"] == {"comment": "", "cause": "", "result_refs": feedback()["result_refs"]}


def test_review_feedback_takes_at_most_ten_result_references_of_their_own_task_and_attempt():
    ten = [{"task_id": f"R{i}", "attempt": i + 1, "result_ref": f"result://R{i}/{i + 1}"} for i in range(10)]
    assert envelope(attempt=2, review_feedback={"result_refs": ten})["review_feedback"]["result_refs"] == ten
    eleven = ten + [{"task_id": "R10", "attempt": 1, "result_ref": "result://R10/1"}]
    for refs in (eleven,
                 [{"task_id": "R1", "attempt": 1, "result_ref": "result://R2/1"}],       # another task
                 [{"task_id": "R1", "attempt": 1, "result_ref": "result://R1/2"}]):      # another attempt
        with pytest.raises(EnvelopeError) as raised:
            envelope(attempt=2, review_feedback={"result_refs": refs})
        assert raised.value.field.startswith("review_feedback.result_refs")


@pytest.mark.parametrize(("value", "field"), [
    ("Rename it", "review_feedback"),
    ({}, "review_feedback"),
    ({"comment": " ", "cause": "", "result_refs": []}, "review_feedback"),
    ({"comment": "x" * 501}, "review_feedback.comment"),
    ({"cause": "x" * 501}, "review_feedback.cause"),
    ({"comment": 5}, "review_feedback.comment"),
    ({"result_refs": "result://R1/1"}, "review_feedback.result_refs"),
    ({"result_refs": ["result://R1/1"]}, "review_feedback.result_refs"),
    ({"result_refs": [{"task_id": "R1", "attempt": 1, "result_ref": "doc://README.md"}]},
     "review_feedback.result_refs.result_ref"),
    ({"result_refs": [{"task_id": "R1", "attempt": 1, "result_ref": "blob:sha256:" + SHA}]},
     "review_feedback.result_refs.result_ref"),
    ({"result_refs": [{"task_id": "R1", "attempt": 0, "result_ref": "result://R1/1"}]},
     "review_feedback.result_refs.attempt"),
    ({"result_refs": [{"task_id": "bad id", "attempt": 1, "result_ref": "result://R1/1"}]},
     "review_feedback.result_refs.task_id"),
])
def test_review_feedback_rejects_invalid_values(value, field):
    with pytest.raises(EnvelopeError) as raised:
        envelope(attempt=2, review_feedback=value)
    assert raised.value.field == field


def test_task_envelope_defaults_and_deduplication():
    env = envelope(depends_on=[], artifact_refs=[f"blob:sha256:{SHA}"] * 2, context_refs=[], file_scope=["a/", "a"],
                   constraints=[], gate=["review", "review"], base_commit="", assignee=None, status="blocked")
    assert env["artifact_refs"] == [f"blob:sha256:{SHA}"]
    assert env["file_scope"] == ["a"] and env["gate"] == ["review"]
    assert env["assignee"] is None and env["base_commit"] == "" and env["depends_on"] == []


def test_task_envelope_forward_compatibility_ignores_unknown_fields():
    received = dict(envelope(), future_field={"x": 1}, command="rm -rf /", api_key="secret")
    env = validate_task_envelope(received)
    assert tuple(env) == TASK_ENVELOPE_FIELDS
    assert "command" not in env and "api_key" not in env and "future_field" not in env
    without_schema = {k: v for k, v in envelope().items() if k != "schema"}
    assert validate_task_envelope(without_schema) == envelope()


def test_task_envelope_rejects_other_schema_versions():
    with pytest.raises(EnvelopeError) as raised:
        validate_task_envelope(dict(envelope(), schema="multiagent.task_envelope/2"))
    assert raised.value.field == "schema"


@pytest.mark.parametrize(("changes", "field"), [
    ({"task_id": "bad id"}, "task_id"),
    ({"group_id": "1G"}, "group_id"),
    ({"revision": 0}, "revision"),
    ({"revision": True}, "revision"),
    ({"attempt": -1}, "attempt"),
    ({"status": "open"}, "status"),
    ({"objective": " "}, "objective"),
    ({"objective": "x" * 4001}, "objective"),
    ({"depends_on": [{"task_id": "G5-T01", "requires": "done", "status": "accepted"}]}, "depends_on.requires"),
    ({"depends_on": [{"task_id": "G5-T01", "requires": "accepted", "status": "weird"}]}, "depends_on.status"),
    ({"depends_on": [{"task_id": "G5-T01", "requires": "accepted", "status": "accepted",
                      "result_ref": "result://OTHER/1"}]}, "depends_on.result_ref"),
    ({"depends_on": ["G5-T01"]}, "depends_on"),
    ({"depends_on": [{"task_id": f"T{i}", "requires": "accepted", "status": "ready"}
                     for i in range(51)]}, "depends_on"),
    ({"artifact_refs": ["doc://README.md"]}, "artifact_refs"),
    ({"context_refs": ["http://example.com"]}, "context_refs"),
    ({"context_refs": [f"doc://d{i}.md" for i in range(21)]}, "context_refs"),
    ({"context_refs": "doc://README.md"}, "context_refs"),
    ({"file_scope": ["/etc/passwd"]}, "file_scope"),
    ({"file_scope": ["C:/Users/x"]}, "file_scope"),
    ({"file_scope": ["src/../secret"]}, "file_scope"),
    ({"file_scope": ["src\\a.py"]}, "file_scope"),
    ({"constraints": ["x" * 201]}, "constraints"),
    ({"constraints": [f"c{i}" for i in range(21)]}, "constraints"),
    ({"gate": ["shell:rm -rf /"]}, "gate"),
    ({"gate": ["command:Bad Name"]}, "gate"),
    ({"gate": [f"command:c{i}" for i in range(11)]}, "gate"),
    ({"base_commit": "HEAD"}, "base_commit"),
    ({"base_commit": "abc12"}, "base_commit"),
    ({"events_after": -1}, "events_after"),
])
def test_task_envelope_rejects_invalid_fields(changes, field):
    with pytest.raises(EnvelopeError) as raised:
        envelope(**changes)
    assert raised.value.field == field


def test_unchanged_envelope_answer_is_short_and_carries_the_hash():
    env = envelope()
    answer = unchanged_envelope(env)
    assert answer == {"unchanged": True, "hash": task_envelope_sha256(env), "revision": 7}
    assert len(canonical_json(answer)) < 120


def test_the_envelope_hash_ignores_events_after_and_nothing_else():
    env = envelope()
    digest = task_envelope_sha256(env)
    assert task_envelope_sha256(envelope(events_after=213)) == digest   # an event of another task
    assert envelope_sha256(envelope(events_after=213)) != envelope_sha256(env)  # the generic hash still sees it
    assert task_envelope_sha256({**env, "status": "claimed"}) != digest
    assert task_envelope_sha256({**env, "revision": 8}) != digest
    assert task_envelope_sha256({**env, "gate": ["review"]}) != digest
    assert task_envelope_sha256({**env, "constraints": ["no push", "keep it short"]}) != digest
    assert "events_after" in env  # it is still part of the envelope itself


# -------- task result --------
def test_task_result_is_completed_from_the_task_and_actor():
    res = submit(result())
    assert tuple(res) == TASK_RESULT_FIELDS
    assert res["schema"] == TASK_RESULT_SCHEMA
    assert (res["task_id"], res["attempt"], res["agent"]) == ("G5-T01", 1, "agent:b")
    assert res["contract_changes"] == "" and res["patch"]["blob"] == f"sha256:{SHA}"
    assert result_key(res) == ("G5-T01", 1, SHA) and patch_sha256(res) == SHA


def test_task_result_minimal_has_defaults_and_empty_patch_key():
    res = submit({"summary": "Analysis only."})
    assert res["patch"] is None and res["decisions"] == [] and res["requests"] == [] and res["base_commit"] == ""
    assert result_key(res) == ("G5-T01", 1, "")


def test_task_result_without_optionals_keeps_its_canonical_json_and_hash():
    classic = submit(result())
    legacy = {
        "schema": TASK_RESULT_SCHEMA, "task_id": "G5-T01", "attempt": 1, "agent": "agent:b",
        "base_commit": "2263537", "patch": {"blob": f"sha256:{SHA}", "files": ["multiagent/model_router.py"]},
        "summary": "Added the retry policy with a cap of three attempts.",
        "decisions": ["Retry only on transient errors"], "contract_changes": "",
        "tests_not_run": ["pytest"], "requests": [{"to": "user", "what": "apply the patch"}],
    }
    assert tuple(classic) == TASK_RESULT_FIELDS and classic == legacy
    assert not any(field in classic for field in OPTIONAL_TASK_RESULT_FIELDS)
    assert canonical_json(classic) == canonical_json(legacy)
    assert envelope_sha256(classic) == envelope_sha256(legacy)
    assert same_result(classic, submit(result()))


def test_task_result_preserves_known_optionals_and_drops_unknown_fields():
    res = submit(result(verdict=" ready ", risks=[" retry may delay output "],
                        usage={"tokens": 42, "seconds": 1.5, "model": " local "},
                        paths=["report://run_1", "reports/summary.txt"], command="ignored"))
    assert (*res, "questions") == TASK_RESULT_FIELDS + OPTIONAL_TASK_RESULT_FIELDS   # EXA-T24: test_exa_t24
    assert res["verdict"] == "ready"
    assert res["risks"] == ["retry may delay output"]
    assert res["usage"] == {"tokens": 42, "seconds": 1.5, "model": "local"}
    assert res["paths"] == ["report://run_1", "reports/summary.txt"]
    assert "command" not in res


@pytest.mark.parametrize(("changes", "field"), [
    ({"verdict": "unknown"}, "verdict"),
    ({"verdict": "  "}, "verdict"),
    ({"verdict": None}, "verdict"),
    ({"risks": ["x"] * 17}, "risks"),
    ({"risks": ["x" * 301]}, "risks"),
    ({"risks": ["  "]}, "risks"),
    ({"risks": None}, "risks"),
    ({"paths": ["file.txt"] * 65}, "paths"),
    ({"paths": ["x" * 301]}, "paths"),
    ({"paths": ["/absolute/file.txt"]}, "paths"),
    ({"paths": ["C:/absolute/file.txt"]}, "paths"),
    ({"paths": ["folder/../file.txt"]}, "paths"),
    ({"paths": ["folder/./file.txt"]}, "paths"),
    ({"paths": ["folder/"]}, "paths"),
    ({"paths": ["doc://README.md"]}, "paths"),
    ({"paths": None}, "paths"),
    ({"usage": {"boolean": True}}, "usage.boolean"),
    ({"usage": {"text": "x" * 201}}, "usage.text"),
    ({"usage": {"nested": {"a": 1}}}, "usage.nested"),
    ({"usage": {"nested": [1]}}, "usage.nested"),
    ({"usage": {"negative": -1}}, "usage.negative"),
    ({"usage": {"nan": float("nan")}}, "usage.nan"),
    ({"usage": {"infinity": float("inf")}}, "usage.infinity"),
    ({"usage": {"huge": 10**4301}}, "usage.huge"),
    ({"usage": {"extreme": 10**20000}}, "usage.extreme"),
    ({"usage": {"": 1}}, "usage"),
    ({"usage": {"x" * 65: 1}}, "usage"),
    ({"usage": {f"key{i}": i for i in range(17)}}, "usage"),
    ({"usage": None}, "usage"),
])
def test_task_result_rejects_invalid_optionals(changes, field):
    with pytest.raises(EnvelopeError) as raised:
        submit(result(**changes))
    assert raised.value.field == field


@pytest.mark.parametrize("configured", [640, 4300, 10000, 0])
def test_task_result_usage_integer_digit_limit(configured):
    original = sys.get_int_max_str_digits()
    try:
        sys.set_int_max_str_digits(configured)
        max_digits = min(4300, configured) if configured else 4300
        allowed = 10**max_digits - 1
        accepted = submit(result(usage={"count": allowed}))
        assert accepted["usage"]["count"] == allowed
        with pytest.raises(EnvelopeError) as raised:
            submit(result(usage={"count": 10**max_digits}))
        assert raised.value.field == "usage.count"
    finally:
        sys.set_int_max_str_digits(original)


def test_task_result_optional_content_changes_replay_and_hash():
    classic = submit(result())
    with_options = submit(result(verdict="ready", risks=[], usage={}, paths=[]))
    changed = submit(result(verdict="blocked", risks=[], usage={}, paths=[]))
    assert not same_result(classic, with_options)
    assert not same_result(with_options, changed)
    assert envelope_sha256(classic) != envelope_sha256(with_options)
    assert envelope_sha256(with_options) != envelope_sha256(changed)


def test_task_result_usage_negative_zero_replays_as_zero():
    negative, positive = submit(result(usage={"x": -0.0})), submit(result(usage={"x": 0.0}))
    assert canonical_json(negative["usage"]) == b'{"x":0.0}'
    assert same_result(negative, positive)


def test_task_result_optional_fields_obey_exact_byte_limit():
    paths = [f"file_{i}_".ljust(250, "x") for i in range(60)]
    base = submit(result(paths=paths))
    padding = MAX_RESULT_BYTES - len(canonical_json(base))
    assert 1 <= padding <= 1500
    exact = submit(result(paths=paths, summary=base["summary"] + "s" * padding))
    assert len(canonical_json(exact)) == MAX_RESULT_BYTES
    with pytest.raises(EnvelopeError) as raised:
        submit(result(paths=paths, summary=base["summary"] + "s" * (padding + 1)))
    assert raised.value.field == "result" and str(MAX_RESULT_BYTES) in str(raised.value)


def test_task_result_matching_identity_is_accepted_and_mismatch_rejected():
    submit(result(schema=TASK_RESULT_SCHEMA, task_id="G5-T01", attempt=1, agent="agent:b"))
    for field, value in (("task_id", "G5-T09"), ("attempt", 2), ("agent", "agent:c")):
        with pytest.raises(EnvelopeError) as raised:
            submit(result(**{field: value}))
        assert raised.value.field == field
    with pytest.raises(EnvelopeError) as raised:
        submit(result(schema="multiagent.task_result/2"))
    assert raised.value.field == "schema"


def test_task_result_forward_compatibility_drops_unknown_fields():
    res = submit(result(conversation="...long transcript...", command="git push", token="secret"))
    assert tuple(res) == TASK_RESULT_FIELDS


@pytest.mark.parametrize(("changes", "field"), [
    ({"summary": ""}, "summary"),
    ({"summary": "x" * 1501}, "summary"),
    ({"decisions": ["x" * 301]}, "decisions"),
    ({"decisions": [f"d{i}" for i in range(21)]}, "decisions"),
    ({"contract_changes": "x" * 1501}, "contract_changes"),
    ({"tests_not_run": [f"t{i}" for i in range(21)]}, "tests_not_run"),
    ({"requests": [{"to": "user"}]}, "requests.what"),
    ({"requests": [{"to": "u", "what": "w"}] * 11}, "requests"),
    ({"requests": ["apply"]}, "requests"),
    ({"base_commit": "main"}, "base_commit"),
    ({"patch": "diff --git a b"}, "patch"),
    ({"patch": {"blob": f"blob:sha256:{SHA}", "files": []}}, "patch.blob"),
    ({"patch": {"blob": "sha256:abc", "files": []}}, "patch.blob"),
    ({"patch": {"blob": f"sha256:{SHA}", "files": ["/abs/path.py"]}}, "patch.files"),
    ({"patch": {"blob": f"sha256:{SHA}", "files": [f"f{i}.py" for i in range(201)]}}, "patch.files"),
])
def test_task_result_rejects_invalid_fields(changes, field):
    with pytest.raises(EnvelopeError) as raised:
        submit(result(**changes))
    assert raised.value.field == field


def test_task_result_identity_arguments_are_validated():
    with pytest.raises(EnvelopeError):
        submit(result(), attempt=0)
    with pytest.raises(EnvelopeError):
        submit(result(), task_id="bad id")


def test_task_result_total_size_limit():
    big = result(summary="s" * 1500, decisions=["d" * 300] * 20, contract_changes="c" * 1500,
                 tests_not_run=["t" * 200] * 20, requests=[{"to": "u" * 100, "what": "w" * 200}] * 10)
    with pytest.raises(EnvelopeError) as raised:
        submit(big)
    assert raised.value.field == "result" and str(MAX_RESULT_BYTES) in str(raised.value)
    assert len(canonical_json(submit(result(summary="s" * 1500)))) <= MAX_RESULT_BYTES


def test_same_result_detects_a_replay_and_a_different_content():
    first = submit(result())
    assert same_result(first, submit(json.loads(json.dumps(result()))))
    assert not same_result(first, submit(result(summary="Other summary.")))


# -------- a text over its limit (ORQ-T69) --------
HEAD = ("The review keeps the verdict as written and quotes the report " * 5)[:249] + ";"    # 250 characters
TAIL = ("then it lists the six findings in the order of the report " * 3)[:119]
LONG_DECISION = HEAD + " " + TAIL                                                          # 370 characters
SPLIT_NOTE = "decisions[{}] split in two by the framework, wording unchanged"


def rejoined(first: str, second: str) -> str:
    """The two pieces of a split item put back together: what the item said before the split."""
    assert second.startswith("(cont.) ")
    return first + " " + second[len("(cont.) "):]


def test_a_long_decision_is_split_at_its_last_sentence_mark_and_nothing_else_changes():
    assert len(LONG_DECISION) == 370 and len(HEAD) == 250
    data = result(decisions=["Short one", LONG_DECISION])
    original = json.loads(json.dumps(data))
    with pytest.raises(EnvelopeError):
        submit(data)

    repaired, notes = split_overlong_texts(data)

    assert notes == [SPLIT_NOTE.format(1)]
    assert repaired["decisions"] == ["Short one", HEAD, "(cont.) " + TAIL]
    assert {key: value for key, value in repaired.items() if key != "decisions"} == \
        {key: value for key, value in original.items() if key != "decisions"}
    assert data == original                                            # the caller's envelope is not touched
    assert submit(repaired)["decisions"] == ["Short one", HEAD, "(cont.) " + TAIL]


@pytest.mark.parametrize("text", [
    ("Every word stays on one line without any sentence mark " * 7)[:370],
    ("A long first sentence without marks " * 9)[:319] + "; " + ("and a short end " * 4).strip(),
])
def test_a_long_decision_without_a_sentence_mark_before_the_limit_is_not_repaired(text):
    assert len(text.strip()) > 300
    data = result(decisions=[text])
    repaired, notes = split_overlong_texts(data)
    assert notes == [] and repaired == data


def test_a_split_that_passes_the_number_of_decisions_joins_two_others():
    short = [f"decision {index}" for index in range(19)]
    data = result(decisions=[LONG_DECISION, *short])
    repaired, notes = split_overlong_texts(data)
    assert notes == [SPLIT_NOTE.format(0), "decisions: 21 entries joined into 20 by the framework, wording unchanged"]
    assert submit(repaired)["decisions"] == [HEAD, "(cont.) " + TAIL + "\n\n" + short[0], *short[1:]]


def test_a_split_is_not_made_when_the_decisions_do_not_fit_even_joined():
    data = result(decisions=[LONG_DECISION] + ["x" * 200] * 19)
    repaired, notes = split_overlong_texts(data)
    assert notes == [] and repaired == data and len(repaired["decisions"]) == 20


def test_a_long_summary_or_contract_change_is_never_repaired():
    data = result(summary="One sentence of the summary. " * 60, contract_changes="One change, then another. " * 70)
    repaired, notes = split_overlong_texts(data)
    assert notes == [] and repaired == data
    with pytest.raises(EnvelopeError) as raised:
        submit(repaired)
    assert (raised.value.field, raised.value.reason, raised.value.index) == ("summary", "too_long", None)


def test_the_split_keeps_every_word_of_decisions_risks_and_tests_not_run():
    risk = ("The cache may serve an old answer for a while. " * 8).strip()           # 375 characters, ". " marks
    skipped = ("the GUI suite, the slow benchmark, the CLI parity run, the docs build " * 3).strip()   # ", " marks
    data = result(decisions=[LONG_DECISION], risks=[risk], tests_not_run=[skipped])
    assert len(risk) > 300 and len(skipped) > 200

    repaired, notes = split_overlong_texts(data)

    assert notes == [SPLIT_NOTE.format(0), "risks[0] split in two by the framework, wording unchanged",
                     "tests_not_run[0] split in two by the framework, wording unchanged"]
    for field, before in (("decisions", LONG_DECISION), ("risks", risk), ("tests_not_run", skipped)):
        first, second = repaired[field]
        assert rejoined(first, second) == before, field                 # 0 characters lost
        assert first.endswith((";", ".", ",")), field
    validated = submit(repaired)
    assert validated["risks"] == repaired["risks"] and validated["tests_not_run"] == repaired["tests_not_run"]


def test_a_text_over_its_limit_says_why_and_where_and_the_service_passes_it_on():
    from multiagent.services.envelopes import _from_envelope_error

    with pytest.raises(EnvelopeError) as raised:
        submit(result(decisions=["fine", "x" * 301]))
    error = raised.value
    assert (error.field, error.reason, error.index, error.limit) == ("decisions", "too_long", 1, 300)
    assert str(error) == "decisions is longer than 300 characters"                 # the message is unchanged
    assert _from_envelope_error(error).details == {"field": "decisions", "reason": "too_long", "index": 1, "limit": 300}

    with pytest.raises(EnvelopeError) as raised:
        submit(result(summary="s" * 1501))
    assert _from_envelope_error(raised.value).details == {"field": "summary", "reason": "too_long", "limit": 1500}
    with pytest.raises(EnvelopeError) as raised:
        submit(result(summary=""))
    assert _from_envelope_error(raised.value).details == {"field": "summary"}


def test_the_envelope_module_imports_no_database_services_or_processes():
    path = Path(__file__).resolve().parents[1] / "multiagent" / "tasks" / "envelopes.py"
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                 else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
        for name in names:
            assert not any(part in name for part in ("db", "services", "sqlite3", "subprocess", "commands")), name
