# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T08: framework-owned result references do not request secret approval."""
from __future__ import annotations

import hashlib
import json

from multiagent.executors.contract import ExecutorLaunchRequest
from multiagent.tasks.envelopes import build_task_envelope
from test_executor_secret_gate import SECRET, approvals, gui, launches, make_task, run


AUTHOR = "gui-executor-0f3a9c2e7b1d4856a0c9e3f7b2d6a8c1"
REVIEWER = "REVIEW-T08"
REF = f"result://{AUTHOR}/1"


def reviewer_task(gui, *, refs=None, constraints=None):
    services = gui.services
    make_task(gui, AUTHOR, "Summarize the current project.")
    assert run(gui, AUTHOR, "codex_cli")["outcome"] == "submitted"
    services.tasks.create_task("SEC", REVIEWER, "Review task", actor="user",
                               objective="Review the submitted result.",
                               depends_on=[{"task_id": AUTHOR, "requires": "submitted"}])
    services.envelopes.set_task_context(REVIEWER, actor="user", context_refs=refs or [REF],
                                        constraints=constraints or [])
    return services


def test_framework_result_ref_launches_without_secret_approval(gui):
    services = reviewer_task(gui)
    before = len(launches(gui, "codex_cli"))

    out = run(gui, REVIEWER, "codex_cli")

    assert out["outcome"] == "submitted"
    assert approvals(services) == []
    assert len(launches(gui, "codex_cli")) == before + 1


def test_real_secret_in_constraints_still_requires_approval(gui):
    services = reviewer_task(gui, constraints=[f"Use {SECRET} for the check."])
    before = len(launches(gui, "codex_cli"))

    out = run(gui, REVIEWER, "codex_cli")

    assert out["outcome"] == "secret_review_required"
    assert out["secret_review"]["secret_types"] == ["secret_key"]
    assert approvals(services)[0]["secret_types"] == ["secret_key"]
    assert len(launches(gui, "codex_cli")) == before


def test_unowned_result_ref_still_requires_approval(gui):
    unknown = "gui-executor-123456789abcdef0123456789abcdef0"
    services = reviewer_task(gui, refs=[f"result://{unknown}/1"])
    before = len(launches(gui, "codex_cli"))

    out = run(gui, REVIEWER, "codex_cli")

    assert out["outcome"] == "secret_review_required"
    assert "long_token" in out["secret_review"]["secret_types"]
    assert len(approvals(services)) == 1
    assert len(launches(gui, "codex_cli")) == before


def test_real_secret_beside_framework_ref_is_masked_without_author_id(gui):
    services = reviewer_task(gui, refs=[REF, f"result://{SECRET}/1"])
    before = len(launches(gui, "codex_cli"))

    out = run(gui, REVIEWER, "codex_cli")

    assert out["outcome"] == "secret_review_required"
    assert "long_token" in out["secret_review"]["secret_types"]
    (approval,) = approvals(services)
    assert AUTHOR not in approval["masked_sample"]
    assert SECRET not in approval["masked_sample"]
    assert len(launches(gui, "codex_cli")) == before


def test_secret_without_framework_ids_keeps_previous_digest(gui, tmp_path):
    class NoPrompt:
        adapter_id = "codex_cli"

        def render_prompt(self, request):
            return ""

    envelope = build_task_envelope(task_id="T1", group_id="SEC", revision=1, attempt=1,
                                   assignee=None, status="ready", objective="Review the task.",
                                   constraints=[f"Use {SECRET} for the check."])
    request = ExecutorLaunchRequest(task_id="T1", task_envelope=envelope, workdir=tmp_path)
    stable = {key: value for key, value in envelope.items()
              if key not in {"attempt", "revision", "status", "assignee", "events_after", "data_class", "depends_on"}}
    body = json.dumps(stable, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    expected = hashlib.sha256(f"{body}\x1f{SECRET}".encode("utf-8")).hexdigest()

    blocked = gui.services.executors._secret_gate(NoPrompt(), request)

    assert blocked is not None and blocked.status == "secret_review_required"
    assert blocked.secret_review["sha256"] == expected
    (approval,) = approvals(gui.services)
    assert approval["sha256"] == expected


class EmptyPrompt:
    adapter_id = "codex_cli"

    def render_prompt(self, request):
        return ""


def check_envelope(gui, tmp_path, **changes):
    envelope = build_task_envelope(task_id="T1", group_id="SEC", revision=1, attempt=1,
                                   assignee=None, status="ready", objective="Review the task.")
    envelope.update(changes)
    request = ExecutorLaunchRequest(task_id=envelope["task_id"], task_envelope=envelope,
                                    workdir=tmp_path)
    return gui.services.executors._secret_gate(EmptyPrompt(), request)


def test_task_id_prefix_does_not_hide_a_real_secret(gui, tmp_path):
    secret = "sk_live_0123456789ABCDEF"
    blocked = check_envelope(gui, tmp_path, task_id="sk_live_", objective=f"Use {secret}.")

    assert blocked is not None and blocked.status == "secret_review_required"
    assert blocked.secret_review["secret_types"] == ["secret_key"]


def test_assignee_prefix_does_not_hide_a_real_secret(gui, tmp_path):
    secret = "sk_live_0123456789ABCDEF"
    blocked = check_envelope(gui, tmp_path, assignee="sk_live_", constraints=[f"Use {secret}."])

    assert blocked is not None and blocked.status == "secret_review_required"
    assert blocked.secret_review["secret_types"] == ["secret_key"]


def test_owned_ref_with_suffix_is_still_scanned(gui, tmp_path):
    blocked = check_envelope(
        gui, tmp_path, depends_on=[{"task_id": AUTHOR, "requires": "submitted", "status": "submitted"}],
        context_refs=[f"{REF}x"])

    assert blocked is not None and blocked.status == "secret_review_required"
    assert "long_token" in blocked.secret_review["secret_types"]


def test_unowned_result_ref_is_scanned_even_with_owned_dependency(gui, tmp_path):
    unknown = "gui-executor-123456789abcdef0123456789abcdef0"
    blocked = check_envelope(
        gui, tmp_path, depends_on=[{"task_id": AUTHOR, "requires": "submitted", "status": "submitted"}],
        context_refs=[f"result://{unknown}/1"])

    assert blocked is not None and blocked.status == "secret_review_required"
    assert "long_token" in blocked.secret_review["secret_types"]

def test_own_and_review_result_refs_are_excluded_only_as_complete_items(gui, tmp_path):
    own = check_envelope(gui, tmp_path, task_id=AUTHOR, context_refs=[REF])
    reviewed = check_envelope(gui, tmp_path, context_refs=[REF],
                              review_feedback={"result_refs": [{"task_id": AUTHOR}]})

    assert own is None
    assert reviewed is None


def test_nonlist_context_and_nontext_elements_are_scanned(gui, tmp_path):
    dependency = [{"task_id": AUTHOR, "requires": "submitted", "status": "submitted"}]
    nonlist = check_envelope(gui, tmp_path, depends_on=dependency,
                             context_refs={"ref": REF})
    nontext = check_envelope(gui, tmp_path, depends_on=dependency,
                             context_refs=[{"ref": REF}])

    assert nonlist is not None and nonlist.status == "secret_review_required"
    assert "long_token" in nonlist.secret_review["secret_types"]
    assert nontext is not None and nontext.status == "secret_review_required"
    assert "long_token" in nontext.secret_review["secret_types"]


def test_task_id_that_is_a_real_key_does_not_make_its_ref_owned(gui, tmp_path):
    # A task id is chosen by the caller: one that is itself a typed key does not make its result:// ref the framework's.
    key = "sk_live_0123456789ABCDEF"
    own = check_envelope(gui, tmp_path, task_id=key, context_refs=[f"result://{key}/1"])
    dependency = check_envelope(gui, tmp_path, depends_on=[{"task_id": key, "requires": "submitted"}],
                                context_refs=[f"result://{key}/1"])

    for blocked in (own, dependency):
        assert blocked is not None and blocked.status == "secret_review_required"
        assert "secret_key" in blocked.secret_review["secret_types"]


def test_framework_shaped_ids_stay_owned_after_the_key_check(gui, tmp_path):
    # The ids the framework makes only match the generic long-token rule: their own refs are still left out.
    assert check_envelope(gui, tmp_path, task_id=AUTHOR, context_refs=[REF]) is None


def test_typed_key_as_review_result_ref_id_is_still_stopped(gui, tmp_path):
    key = "sk_live_0123456789ABCDEF"
    blocked = check_envelope(gui, tmp_path, context_refs=[f"result://{key}/1"],
                             review_feedback={"result_refs": [{"task_id": key}]})

    assert blocked is not None and blocked.status == "secret_review_required"
    assert "secret_key" in blocked.secret_review["secret_types"]


def test_variants_of_an_owned_ref_are_scanned(gui, tmp_path):
    variants = [f"RESULT://{AUTHOR}/1", f"{REF}/", f"result://{AUTHOR}//1",
                f"result://{AUTHOR}/\u0661", f" {REF}"]
    for variant in variants:
        blocked = check_envelope(gui, tmp_path, task_id=AUTHOR, context_refs=[variant])
        assert blocked is not None, variant
        assert blocked.status == "secret_review_required", variant
        assert "long_token" in blocked.secret_review["secret_types"], variant


def test_malformed_ownership_inputs_do_not_make_a_ref_owned(gui, tmp_path):
    cases = [
        {"depends_on": [AUTHOR, None, 5, ["x"]]},
        {"review_feedback": {"result_refs": [AUTHOR, None, 7]}},
        {"depends_on": [{"requires": "submitted"}, {"task_id": None}]},
        {"task_id": 12345},
        {"task_id": ["a", AUTHOR]},
    ]
    for changes in cases:
        blocked = check_envelope(gui, tmp_path, context_refs=[REF], **changes)
        assert blocked is not None, changes
        assert blocked.status == "secret_review_required", changes
        assert "long_token" in blocked.secret_review["secret_types"], changes


def test_accepted_residual_token_like_own_task_id_ref_is_not_stopped(gui, tmp_path):
    # Documented behaviour (SEC-T08 round 3 decision): a caller-chosen task id that only looks like a generic long
    # token counts as owned. The base already removed that id from the prompt and sent it unscanned as the task id,
    # so excluding its exact result://<id>/<n> ref (user's Option B) adds no new exposure.
    own_id = "opaque-9f8e7d6c5b4a39281706f5e4d3c2b1a0"
    assert check_envelope(gui, tmp_path, task_id=own_id, context_refs=[f"result://{own_id}/1"]) is None
