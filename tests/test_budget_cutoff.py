# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""USO-T04: the budget cut guard of the call chain (order 300) and the wiring of ``notify_budgets``.

Synthetic and offline: scripted providers, invented prices (a rate card that exists only in these tests) and invented
budgets. Three layers:

* the guard on its own, with a fake budget reader (``notify_budgets`` answering a state written by the test, and a
  ``reserving`` section that keeps the reservations in memory), so the arithmetic, the unknown-price rule, the modes, the
  approvals and the reservations are exercised without a database;
* the real services: the reservation as a write transaction (two calls against one budget, a failed call, a crashed one),
  the route that approves a spend (the unauthenticated ``/api/v1`` never does), and the exact figures of ``budgets()``;
* the real engine: a paid call that would pass a budget in cut mode waits as ``WAITING_HUMAN`` until a person approves it
  (one approval, one call) or rejects it (the run fails); a run with no budget is what it always was; and
  ``notify_budgets`` is announced by the guard and after every recorded call.
"""
from __future__ import annotations

import contextlib
import dataclasses
import json
import logging
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from cmp_harness import Provider, events, get, names, start
from multiagent import cli, model_checks
from multiagent.api import create_app
from multiagent.budget_cut import (
    CAUSE_OUTPUT_UNBOUNDED, EVENT_APPROVED, EVENT_REJECTED, EVENT_RELEASED, GUARD_NAME, REASON_CURRENCY_NOT_PRICED,
    REASON_OVER_BUDGET, REASON_PRICE_UNKNOWN, BudgetGuard, BudgetHold, BudgetPolicy, BudgetUnavailable, granted_approvals,
    policy_from_settings,
)
from multiagent.call_guards import (
    ORDER_BUDGET, PROCEED, CallContext, CallGuardChain, GuardEnvironment, Pause, build_call_guards,
)
from multiagent.catalog import CatalogError, ModelSpec
from multiagent.config import Settings, UsageBudget
from multiagent.adapters.base import LLMResponse
from multiagent.adapters.gemini import GeminiAdapter
from multiagent.adapters.openai_cloud import OpenAIAdapter
from multiagent.contracts import ContentOutput, RunStatus, SocialPostRequest, WaitingReason
from multiagent.errors import (
    AuthenticationError, ContextBudgetError, InvalidStateTransition, LimitAfterFailure, ModelUnavailable, ProviderRefused,
    ProviderRequestError, ProviderUnavailable, QuotaExceeded, RateLimitExceeded, StructuredOutputError,
)
from multiagent.gui.threads_api import build_thread
from multiagent.gui.token import ensure_token
from multiagent.observability import TokenUsageRecord
from multiagent.services import ApplicationServices
from multiagent.services.usage import _REFUSED_ERRORS, BUDGET_EVENT, RESERVED_EVENT, SETTLED_EVENT

# --- synthetic prices, calls and a fake budget reader --------------------------------------------------------------


def rate(amount: float, currency: str = "USD", **overrides: Any) -> dict[str, Any]:
    side = {"amount": amount, "denominator": 1, "unit": "token", "currency": currency,
            "source": "synthetic rate card of the tests", "provenance": "catalog_declared",
            "valid_from": "2026-01-01T00:00:00Z", "valid_until": "2036-01-01T00:00:00Z"}
    side.update(overrides)
    return side


def pricing(input_rate: float, output_rate: float, **overrides: Any) -> dict[str, Any]:
    return {"input": rate(input_rate, **overrides), "output": rate(output_rate, **overrides)}


def spec(model_id: str = "paid", block: dict[str, Any] | None = None, **fields: Any) -> ModelSpec:
    return ModelSpec(id=model_id, provider="lab", model=model_id, tier="cloud", structured_output=True, web=False,
                     pricing=block, **fields)


# 1000 input tokens at 0.001 and the 4096 output tokens the model declares at 0.001 are 5.096 in the currency of the card.
PAID = spec("paid", pricing(0.001, 0.001), max_output_tokens=4096)


def call(model: ModelSpec = PAID, **fields: Any) -> CallContext:
    values: dict[str, Any] = {"model_id": model.id, "spec": model, "run_id": "run-1", "step_id": "create", "attempt": 1,
                              "ordinal": 1, "estimated_input_tokens": 1000}
    values.update(fields)
    return CallContext(**values)


def row(*, budget_id: str = "cap", scope: str = "run", amount: float = 10.0, used: float = 0.0, mode: str = "cut",
        currency: str = "USD", run_id: str | None = "run-1", project: str | None = None, complete: bool = True,
        period: str | None = None, used_exact: float | None = None) -> dict[str, Any]:
    found = {"budget_id": budget_id, "scope": scope, "project": project, "run_id": run_id if scope == "run" else None,
             "period": period or ("all" if scope == "project" else "2026-10" if scope == "month" else None),
             "currency": currency, "amount": amount, "used": used, "remaining": max(0.0, round(amount - used, 6)),
             "percent": round(used / amount * 100, 2), "state": "ok", "mode": mode, "complete": complete}
    if used_exact is not None:
        found["used_exact"] = used_exact
    return found


class Reader:
    """The usage service as the guard sees it: ``notify_budgets`` answers the state written by the test and ``reserving``
    is the exclusive section, with the reservations kept in memory (a booking counts for the next section at once)."""

    def __init__(self, *rows: dict[str, Any], raises: Exception | None = None, reserved: dict[str, Any] | None = None):
        self.rows, self.raises, self.asked = list(rows), raises, []
        self.reserved = {key: Decimal(str(value)) for key, value in (reserved or {}).items()}
        self.booked: list[dict[str, Any]] = []
        self.settled: list[str] = []
        self.sections = 0

    def notify_budgets(self, *, run_id=None):
        self.asked.append(run_id)
        if self.raises is not None:
            raise self.raises
        return {"status": self.rows, "emitted": []}

    @contextmanager
    def reserving(self, *, run_id=None):
        self.sections += 1
        yield BudgetHold(status={"status": self.rows}, reserved=dict(self.reserved), reserve=self._book)

    def _book(self, payload):
        self.booked.append(dict(payload))
        for key in payload["budgets"]:
            self.reserved[key] = self.reserved.get(key, Decimal(0)) + Decimal(payload["amount"])
        return f"r{len(self.booked)}"

    def settle(self, reservation_id):
        self.settled.append(reservation_id)
        return True


class PlainReader:
    """A reader that cannot reserve (only ``notify_budgets``): the guard compares without reservations."""

    def __init__(self, *rows: dict[str, Any]):
        self.rows = list(rows)

    def notify_budgets(self, *, run_id=None):
        return {"status": self.rows, "emitted": []}


def guard(*rows: dict[str, Any], cut: bool = True, emitted: list | None = None, **reader):
    sink = emitted if emitted is not None else []
    made = BudgetGuard(BudgetPolicy(reader=Reader(*rows, **reader), cut=cut),
                       emit=lambda event_type, payload: sink.append((event_type, payload)))
    made.sink, made.reader = sink, made.policy.reader
    return made


STATE = {"id": "run-1", "events": [], "llm_calls": 0, "max_llm_calls": 10}
# The fingerprint of a breach: budget, run, period, currency, amount (as written) and reason.
KEY = "cap|run-1|None|USD|10|over_budget"
MONTH_KEY = "month||2026-10|USD|1|over_budget"


def approved(*, approval_id: str = "a1", breaches=(KEY,), step_id="create", attempt=1, model_id="paid", ordinal=1, retry=0,
             estimate_amount: str | None = "5.096"):
    return {"event_type": EVENT_APPROVED, "payload": {"approval_id": approval_id, "step_id": step_id, "attempt": attempt,
                                                      "model_id": model_id, "ordinal": ordinal, "retry": retry,
                                                      "breaches": list(breaches), "estimate_amount": estimate_amount}}


def released(approval_id: str = "a1"):
    return {"event_type": EVENT_RELEASED, "payload": {"approval_id": approval_id}}


def test_past_unknown_cost_holds_a_paid_call_and_names_the_count():
    status = row(amount=10, used=2, complete=False)
    status["cost_unknown_records"] = 2
    status["cost_unknown_reasons"] = {"human_step": 1, "no_price_evidence": 1}
    made = guard(status)
    verdict = made.check(call(), STATE)
    assert isinstance(verdict, Pause)
    breach = verdict.request["breaches"][0]
    assert breach["reason"] == "past_cost_unknown"
    assert breach["unknown_count"] == 1
    assert "1 earlier call" in verdict.message


def test_past_unknown_cost_is_named_alongside_a_known_overage():
    status = row(amount=10, used=7, complete=False)
    status["cost_unknown_records"] = 1
    status["cost_unknown_reasons"] = {"no_price_evidence": 1}
    verdict = guard(status).check(call(), STATE)
    assert isinstance(verdict, Pause)
    assert {item["reason"] for item in verdict.request["breaches"]} == {
        REASON_OVER_BUDGET, "past_cost_unknown"}


def test_approval_of_past_unknown_cost_lasts_until_the_count_grows():
    status = row(amount=10, used=2, complete=False)
    status["cost_unknown_records"] = 1
    status["cost_unknown_reasons"] = {"no_price_evidence": 1}
    made = guard(status)
    held = made.check(call(), STATE)
    key = held.request["breaches"][0]["key"]
    consent = approved(breaches=(key,))
    state = {**STATE, "events": [consent]}
    assert made.check(call(), state) is PROCEED
    made.reader.reserved.clear()   # the first call reported its real, smaller usage
    state = {**STATE, "events": [consent, {"event_type": EVENT_RELEASED, "payload": made.sink[-1][1]}]}
    assert made.check(call(ordinal=2), state) is PROCEED
    made.reader.reserved.clear()
    status["cost_unknown_records"] = 2
    status["cost_unknown_reasons"] = {"no_price_evidence": 2}
    again = made.check(call(ordinal=3), state)
    assert isinstance(again, Pause)
    assert again.request["breaches"][0]["unknown_count"] == 2


PAST_KEY = "cap|run-1|None|USD|10|past_cost_unknown|1"
UNPRICED_KEY = "cap|run-1|None|USD|10|price_unknown"


def unknown_row(count: int = 1, *, amount: float = 10, used: float = 2, **fields: Any) -> dict[str, Any]:
    """A cut budget with ``count`` earlier calls whose cost nobody can bound."""
    return {**row(amount=amount, used=used, complete=False), "cost_unknown_records": count,
            "cost_unknown_uncovered_records": count, "cost_unknown_reasons": {"no_price_evidence": count}, **fields}


def spent(*breaches: str, approval_id: str = "a0", step_id: str = "create", attempt: int = 1):
    return {"event_type": EVENT_RELEASED, "payload": {"approval_id": approval_id, "step_id": step_id, "attempt": attempt,
                                                      "breaches": list(breaches)}}


def test_the_yes_to_earlier_unknown_costs_also_covers_the_calls_the_step_makes_before_the_held_one():
    # The step starts its router call over after a pause, so the call at position 1 comes before the held one (position 2).
    made = guard(unknown_row())
    state = {**STATE, "events": [approved(breaches=(PAST_KEY,), ordinal=2)]}
    assert made.check(call(), state) is PROCEED and made.sink == []          # the yes for position 2 is still unspent
    made.reader.reserved.clear()                                             # the first call ended without spending anything
    assert made.check(call(ordinal=2), state) is PROCEED
    assert [payload["approval_id"] for _, payload in made.sink] == ["a1"]     # and the held call spends it


def test_a_yes_to_earlier_unknown_costs_also_covers_fewer_of_them():
    yes = approved(breaches=(PAST_KEY[:-1] + "2",), ordinal=2)
    state = {**STATE, "events": [yes]}
    assert guard(unknown_row(2)).check(call(), state) is PROCEED
    assert guard(unknown_row(1)).check(call(), state) is PROCEED             # one of the two turned out to be free
    assert isinstance(guard(unknown_row(3)).check(call(), state), Pause)
    assert isinstance(guard(unknown_row(1, amount=20)).check(call(), state), Pause)      # the budget is another one
    made = guard(unknown_row(1))
    assert made.check(call(ordinal=2), state) is PROCEED                     # the held call spends the yes, and says for what
    assert [(event, payload["breaches"]) for event, payload in made.sink] == [(EVENT_RELEASED, [PAST_KEY])]


def test_the_unknown_costs_of_a_project_do_not_hold_a_call_with_no_run_and_no_project():
    of_alpha = {**unknown_row(), "scope": "project", "project": "alpha", "run_id": None, "period": "all"}
    outside = call(run_id=None)
    assert guard(of_alpha).check(outside, {}) is PROCEED                     # a new chat adds nothing to that budget
    over = guard({**of_alpha, "used": 9}).check(outside, {})
    assert [breach["reason"] for breach in over.request["breaches"]] == [REASON_OVER_BUDGET]
    for state in (STATE, {"project_id": "alpha"}):                           # a run whose project is not known, and a draft of it
        held = guard(of_alpha).check(call(run_id=state.get("id")), state)
        assert [breach["reason"] for breach in held.request["breaches"]] == ["past_cost_unknown"]
    assert isinstance(guard({**unknown_row(), "scope": "month", "run_id": None}).check(outside, {}), Pause)


def test_a_yes_to_earlier_unknown_costs_needs_an_approval_id_and_a_way_to_record_what_it_lets_through():
    consent = approved(breaches=(PAST_KEY,), ordinal=2)
    anonymous = {"event_type": EVENT_APPROVED, "payload": {**consent["payload"], "approval_id": ""}}
    assert isinstance(guard(unknown_row()).check(call(), {**STATE, "events": [anonymous]}), Pause)
    mute = BudgetGuard(BudgetPolicy(reader=Reader(unknown_row()), cut=True), emit=None)
    assert isinstance(mute.check(call(), {**STATE, "events": [consent]}), Pause)


def test_an_approval_given_for_this_very_call_is_recorded_as_spent_although_an_earlier_yes_was_enough():
    made = guard(unknown_row())
    state = {**STATE, "events": [approved(breaches=(PAST_KEY,), ordinal=2), approved(approval_id="a2", breaches=(PAST_KEY,))]}
    assert made.check(call(), state) is PROCEED
    ((event_type, payload),) = made.sink
    assert (event_type, payload["approval_id"], payload["breaches"]) == (EVENT_RELEASED, "a2", [PAST_KEY])


def test_an_accepted_unknown_cost_does_not_let_a_later_overspend_through():
    made = guard(unknown_row(used=7))
    verdict = made.check(call(), {**STATE, "events": [approved(breaches=(PAST_KEY,), ordinal=2)]})
    assert isinstance(verdict, Pause) and verdict.request["reasons"] == [REASON_OVER_BUDGET]


def test_a_call_the_person_let_through_without_a_price_is_not_asked_about_again_by_the_same_run():
    status = unknown_row(own_unknown_calls=[{"step_id": "create", "attempt": 1, "records": 1}])
    state = {**STATE, "events": [spent(UNPRICED_KEY)]}
    assert guard(status).check(call(ordinal=2), state) is PROCEED


@pytest.mark.parametrize("own, events_", [
    ([], [spent(UNPRICED_KEY)]),                                                             # the unknown call is of another run
    ([{"step_id": "create", "attempt": 1, "records": 1}], []),                               # nobody let it through
    ([{"step_id": "create", "attempt": 1, "records": 1}], [spent(UNPRICED_KEY, attempt=2)]),  # the yes was for another attempt
    ([{"step_id": "create", "attempt": 1, "records": 1}], [spent(KEY)]),                     # the yes was for an overspend
    ([{"step_id": "create", "attempt": 1, "records": 1}], [spent(UNPRICED_KEY.replace("|10|", "|9|"))]),   # another amount
])
def test_an_unknown_call_nobody_approved_as_such_still_holds_the_next_one(own, events_):
    verdict = guard(unknown_row(own_unknown_calls=own)).check(call(ordinal=2), {**STATE, "events": events_})
    assert isinstance(verdict, Pause) and verdict.request["breaches"][0]["unknown_count"] == 1


def test_each_approval_without_a_price_answers_for_one_unknown_call_and_the_others_are_counted():
    status = unknown_row(3, own_unknown_calls=[{"step_id": "create", "attempt": 1, "records": 2}])
    verdict = guard(status).check(call(ordinal=2), {**STATE, "events": [spent(UNPRICED_KEY)]})
    assert isinstance(verdict, Pause) and verdict.request["breaches"][0]["unknown_count"] == 2


def test_the_message_says_what_an_approval_covers_and_what_part_of_the_consumption_is_an_estimate():
    message = guard(unknown_row(used=7, used_estimated=1.5)).check(call(), STATE).message
    assert "(7.0 used, 1.5 of it estimated for calls that reported no tokens)" in message
    assert "An approval lets exactly this one call go ahead" in message
    assert "this run does not ask again about those same earlier calls" in message
    plain = guard(row(amount=10, used=7)).check(call(), STATE).message
    assert "estimated" not in plain and plain.endswith("An approval lets exactly this one call go ahead.")


def test_a_breach_carries_the_estimated_part_and_the_provider_of_the_budget():
    (breach,) = guard({**row(amount=10, used=7), "used_estimated": 1.5, "provider": "lab"}).check(call(), STATE).request["breaches"]
    assert breach["estimated"] == 1.5 and breach["provider"] == "lab"


def test_a_call_with_no_run_behind_it_names_what_would_let_it_go_ahead():
    from multiagent.budget_cut import held_outside_a_run
    over_ = guard(row(amount=10, used=7)).check(call(run_id=None), {})
    assert over_ is PROCEED                                            # a run budget never limits a call outside a run
    month = row(budget_id="month", scope="month", amount=10, used=7)
    reason, message = held_outside_a_run(guard(month).check(call(run_id=None), {}))
    assert reason == "budget_cut" and "raise the amount" in message and '"Warn"' in message and "in the configuration" in message
    assert "approve" not in message.lower()                            # there is nothing to approve outside a run
    for held in (guard({**unknown_row(), "scope": "month", "run_id": None}).check(call(run_id=None), {}),
                 guard({**unknown_row(used=9), "scope": "month", "run_id": None}).check(call(run_id=None), {}),
                 guard(month).check(call(spec("free", None), run_id=None), {}),
                 guard({**month, "currency": "MXN"}).check(call(run_id=None), {})):
        reason, message = held_outside_a_run(held)
        assert reason == "budget_unknown_cost" and "A higher amount does not help" in message and '"Warn"' in message
        assert "approve" not in message.lower()


# --- below, at and above the budget --------------------------------------------------------------------------------


def test_a_call_that_stays_below_the_budget_goes_ahead_and_books_its_estimate():
    made = guard(row(amount=100, used=10))
    assert made.check(call(), STATE) is PROCEED
    assert made.sink == []                                           # nothing held, nothing released
    (booking,) = made.reader.booked
    assert (booking["run_id"], booking["step_id"], booking["attempt"], booking["model_id"]) == ("run-1", "create", 1, "paid")
    assert (booking["currency"], booking["amount"], booking["budgets"]) == ("USD", "5.096", ["cap|run-1|USD"])


def test_a_call_that_would_pass_the_budget_pauses_for_a_person_and_books_nothing():
    made = guard(row(amount=10, used=5.0))                           # 5.0 used + about 5.096 for this call
    verdict = made.check(call(), STATE)
    assert isinstance(verdict, Pause) and verdict.waiting_reason == WaitingReason.BUDGET_CUT.value
    request = verdict.request
    assert (request["step_id"], request["attempt"], request["model_id"], request["reasons"]) == (
        "create", 1, "paid", [REASON_OVER_BUDGET])
    (breach,) = request["breaches"]
    assert breach["key"] == KEY and breach["projected"] == pytest.approx(10.096)
    assert (breach["amount"], breach["used"], breach["remaining"], breach["currency"]) == (10.0, 5.0, 5.0, "USD")
    estimate = request["estimate"]
    assert estimate["amount"] == pytest.approx(5.096) and estimate["exact"] == "5.096" and estimate["currency"] == "USD"
    assert (estimate["input_tokens"], estimate["output_tokens"], estimate["output_tokens_source"]) == (
        1000, 4096, "catalog_max_output_tokens")
    assert estimate["price_evidence"]["input"]["source"] == "synthetic rate card of the tests"   # the evidence is shown
    assert "approve" in verdict.message and "'cap'" in verdict.message and "exactly this one call" in verdict.message
    json.dumps(request)                                              # the request travels in an event: it must serialize
    assert made.sink == [] and made.reader.booked == []


def test_spending_exactly_the_amount_is_not_passing_it():
    made = guard(row(amount=10.096, used=5.0))                       # 5.0 + 5.096 == 10.096
    assert made.check(call(), STATE) is PROCEED


def test_a_budget_already_spent_holds_any_priced_call():
    verdict = guard(row(amount=10, used=10)).check(call(), STATE)
    assert isinstance(verdict, Pause) and verdict.request["breaches"][0]["reason"] == REASON_OVER_BUDGET


def test_every_budget_in_breach_is_listed_and_a_budget_below_is_not():
    made = guard(row(budget_id="run-cap", amount=10, used=6), row(budget_id="month-cap", scope="month", amount=500, used=1),
                 row(budget_id="project-cap", scope="project", project="alpha", amount=7, used=3))
    verdict = made.check(call(), {**STATE, "project_id": "p-1", "request": {"project_name": "alpha"}})
    assert [b["budget_id"] for b in verdict.request["breaches"]] == ["run-cap", "project-cap"]


# --- the figures are compared exactly, rounding is for display -----------------------------------------------------

TINY = spec("tiny", pricing(1e-12, 1e-12), max_output_tokens=1)      # 1000 + 1 tokens: 1.001e-09


def test_the_decision_uses_the_unrounded_consumption_not_the_one_cut_for_display():
    # used is shown as 1.0 (six decimals) but is 1.0000004 and the amount is 1.0000001: the budget is already over, and
    # the call, however small, must be held. Compared on the displayed 1.0 it would pass.
    verdict = guard(row(amount=1.0000001, used=1.0, used_exact=1.0000004)).check(call(TINY), STATE)
    assert isinstance(verdict, Pause) and verdict.request["reasons"] == [REASON_OVER_BUDGET]
    assert guard(row(amount=1.0000001, used=1.0, used_exact=1.0)).check(call(TINY), STATE) is PROCEED


def test_no_tolerance_hides_an_excess_however_small():
    assert guard(row(amount=10.096, used=5.0)).check(call(), STATE) is PROCEED                  # exactly the amount
    for amount in (10.0959999995, 10.095999999999):                       # 5e-10 and 1e-12 short: the old 1e-9 slack hid both
        verdict = guard(row(amount=amount, used=5.0)).check(call(), STATE)
        assert isinstance(verdict, Pause), amount


def test_a_row_without_the_exact_consumption_falls_back_to_the_displayed_one():
    assert isinstance(guard(row(amount=10, used=5.0)).check(call(), STATE), Pause)


def test_the_money_of_the_estimate_has_no_binary_noise():
    # 0.1 * 3 is 0.30000000000000004 in binary floats; in decimals a budget of exactly 0.3 is met, not passed.
    triple = spec("triple", pricing(0.1, 0.1), max_output_tokens=2)       # (1 + 2) tokens at 0.1
    assert guard(row(amount=0.3, used=0.0)).check(call(triple, estimated_input_tokens=1), STATE) is PROCEED
    assert isinstance(guard(row(amount=0.29999, used=0.0)).check(call(triple, estimated_input_tokens=1), STATE), Pause)


# --- the cost bound of the answer ----------------------------------------------------------------------------------


def test_a_call_is_priced_at_the_largest_answer_the_model_declares():
    big = spec("big", pricing(0.001, 0.001), max_output_tokens=10_000)
    verdict = guard(row(amount=10, used=0)).check(call(big), STATE)
    assert isinstance(verdict, Pause) and verdict.request["estimate"]["amount"] == pytest.approx(11.0)   # 1000 + 10000 tokens
    assert verdict.request["estimate"]["output_tokens"] == 10_000


def test_a_paid_answer_without_a_declared_maximum_cannot_be_bounded_so_the_call_is_held():
    open_ended = spec("open", pricing(0.001, 0.001))                 # a price, but no max_output_tokens
    verdict = guard(row(amount=1_000_000, used=0)).check(call(open_ended), STATE)
    assert isinstance(verdict, Pause) and verdict.request["reasons"] == [REASON_PRICE_UNKNOWN]
    (breach,) = verdict.request["breaches"]
    assert breach["unknown_cause"] == CAUSE_OUTPUT_UNBOUNDED and breach["projected"] is None
    estimate = verdict.request["estimate"]
    assert estimate["amount"] is None and estimate["output_tokens"] is None and estimate["unknown_cause"] == CAUSE_OUTPUT_UNBOUNDED
    assert estimate["price_evidence"]["output"]["amount"] == 0.001 and "max_output_tokens" in verdict.message


def test_a_free_answer_needs_no_maximum_and_only_the_prompt_is_priced():
    free_output = spec("free-output", pricing(0.001, 0))
    assert guard(row(amount=10, used=0)).check(call(free_output), STATE) is PROCEED              # 1000 tokens: 1.0
    verdict = guard(row(amount=10, used=9.5)).check(call(free_output), STATE)
    assert isinstance(verdict, Pause) and verdict.request["breaches"][0]["reason"] == REASON_OVER_BUDGET
    assert verdict.request["estimate"]["amount"] == pytest.approx(1.0)


@pytest.mark.parametrize("bad", [0, -1, 1.5, True, "4096"])
def test_a_declared_maximum_is_a_positive_whole_number(bad):
    with pytest.raises(CatalogError, match="max_output_tokens"):
        spec("bad", None, max_output_tokens=bad)
    assert spec("none", None).max_output_tokens is None


def test_the_catalog_loads_a_declared_maximum(tmp_path):
    from multiagent.catalog import Catalog

    models = tmp_path / "models.yaml"
    models.write_text("models:\n  m:\n    provider: lab\n    model: m\n    tier: cloud\n    structured_output: true\n"
                      "    web: false\n    max_output_tokens: 8192\n", encoding="utf-8")
    (tmp_path / "agents.yaml").write_text("agents: {}\n", encoding="utf-8")
    assert Catalog(Settings(_env_file=None), catalog_dir=tmp_path).models["m"].max_output_tokens == 8192


# --- no known price is a risk --------------------------------------------------------------------------------------


@pytest.mark.parametrize("model", [
    spec("no-pricing", None),
    spec("expired", pricing(0.001, 0.001, valid_until="2026-01-02T00:00:00Z"), max_output_tokens=4096),
    spec("not-yet", pricing(0.001, 0.001, valid_from="2035-01-01T00:00:00Z"), max_output_tokens=4096),
    spec("no-evidence", pricing(0.001, 0.001, provenance="unknown"), max_output_tokens=4096),
    spec("per-character", pricing(0.001, 0.001, unit="character"), max_output_tokens=4096),
])
def test_a_call_without_usable_price_evidence_pauses_even_far_below_the_budget(model):
    made = guard(row(amount=1_000_000, used=0))
    verdict = made.check(call(model), STATE)
    assert isinstance(verdict, Pause)
    (breach,) = verdict.request["breaches"]
    assert breach["reason"] == REASON_PRICE_UNKNOWN and breach["projected"] is None
    assert verdict.request["estimate"]["amount"] is None and verdict.request["estimate"]["price_evidence"] is None
    assert verdict.request["reasons"] == [REASON_PRICE_UNKNOWN] and made.reader.booked == []


def test_a_call_whose_prompt_was_not_estimated_is_unknown_too():
    verdict = guard(row(amount=1_000_000)).check(call(estimated_input_tokens=0), STATE)
    assert isinstance(verdict, Pause) and verdict.request["reasons"] == [REASON_PRICE_UNKNOWN]
    assert verdict.request["breaches"][0]["unknown_cause"] == "input_tokens_unknown"


def test_a_price_in_another_currency_than_the_budget_cannot_be_compared_so_it_pauses():
    euro = spec("euro", pricing(0.001, 0.001, currency="EUR"), max_output_tokens=4096)
    made = guard(row(amount=1_000_000, currency="USD"))
    verdict = made.check(call(euro), STATE)
    assert isinstance(verdict, Pause) and verdict.request["reasons"] == [REASON_CURRENCY_NOT_PRICED]
    assert made.reader.booked == []                                  # nothing to reserve against a currency it cannot compare
    same = spec("same", pricing(0.001, 0.001), max_output_tokens=4096)
    assert guard(row(amount=1_000_000, currency="usd")).check(call(same), STATE) is PROCEED


def test_a_declared_zero_price_costs_nothing_and_is_never_held_not_even_by_a_spent_budget():
    free = spec("local", pricing(0, 0, provenance="local_no_charge"))
    made = guard(row(amount=10, used=10))
    assert made.check(call(free), STATE) is PROCEED
    assert guard(row(amount=10, used=10, currency="EUR")).check(call(free), STATE) is PROCEED   # zero in any currency
    assert made.reader.booked == [] and made.reader.sections == 0     # a call that costs nothing reserves nothing


def test_an_estimator_that_fails_counts_as_unknown(monkeypatch):
    import multiagent.observability.cost as cost

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(cost, "estimate_call_cost", broken)
    verdict = guard(row(amount=1_000_000)).check(call(), STATE)
    assert isinstance(verdict, Pause) and verdict.request["reasons"] == [REASON_PRICE_UNKNOWN]
    assert verdict.request["breaches"][0]["unknown_cause"] == "estimator_failed"


# --- modes ---------------------------------------------------------------------------------------------------------


def test_a_budget_in_warn_mode_never_holds_a_call_even_when_it_is_passed():
    reader_rows = (row(amount=1, used=5, mode="warn"),)
    made = guard(*reader_rows, cut=False)
    assert made.check(call(), STATE) is PROCEED
    assert made.check(call(spec("unpriced")), STATE) is PROCEED      # not even an unpriced call: it is only a warning
    assert made.reader.sections == 0 and made.reader.booked == []    # and nothing is reserved for a warning


def test_only_the_rows_in_cut_mode_count_when_modes_are_mixed():
    made = guard(row(budget_id="soft", amount=1, used=5, mode="warn"), row(budget_id="hard", amount=100, used=1))
    assert made.check(call(), STATE) is PROCEED
    assert made.reader.booked[0]["budgets"] == ["hard|run-1|USD"]     # only the cut budget is booked against
    verdict = guard(row(budget_id="soft", amount=100, mode="warn"), row(budget_id="hard", amount=3, used=1)).check(call(), STATE)
    assert [b["budget_id"] for b in verdict.request["breaches"]] == ["hard"]


def test_the_budgets_of_other_runs_and_other_projects_do_not_limit_this_call():
    made = guard(row(budget_id="other-run", run_id="run-2", amount=1, used=1),
                 row(budget_id="other-project", scope="project", project="beta", amount=1, used=1))
    state = {**STATE, "project_id": "p-1", "request": {"project_name": "alpha"}}
    assert made.check(call(), state) is PROCEED
    for tied in ("alpha", "p-1"):                                    # a project is matched by its name or its id
        verdict = guard(row(budget_id="mine", scope="project", project=tied, amount=1, used=1)).check(call(), state)
        assert isinstance(verdict, Pause), tied


def test_a_run_whose_project_is_unknown_is_limited_by_every_project_budget():
    made = guard(row(budget_id="alpha-cap", scope="project", project="alpha", amount=1, used=1))
    assert isinstance(made.check(call(), STATE), Pause)              # fail closed: the state names no project


def test_a_month_budget_limits_every_run_and_one_tied_to_a_project_only_its_runs():
    assert isinstance(guard(row(scope="month", amount=1, used=1)).check(call(), STATE), Pause)
    tied = row(scope="month", project="beta", amount=1, used=1)
    state = {**STATE, "project_id": "p-1", "request": {"project_name": "alpha"}}
    assert guard(tied).check(call(), state) is PROCEED


# --- two calls, one budget -----------------------------------------------------------------------------------------


def test_a_call_in_flight_counts_against_the_next_one_so_the_two_cannot_pass_together():
    made = guard(row(scope="month", amount=10, used=0))              # each call is about 5.096: one fits, two do not
    assert made.check(call(run_id="run-1"), STATE) is PROCEED
    verdict = made.check(call(run_id="run-2"), {**STATE, "id": "run-2"})
    assert isinstance(verdict, Pause)
    (breach,) = verdict.request["breaches"]
    assert breach["reason"] == REASON_OVER_BUDGET and breach["reserved"] == pytest.approx(5.096)
    assert breach["projected"] == pytest.approx(10.192) and "reserved by calls in flight" in verdict.message
    assert len(made.reader.booked) == 1                              # the held call booked nothing


def test_reservations_already_in_flight_are_added_to_the_consumption():
    made = guard(row(amount=10, used=0), reserved={"cap|run-1|USD": "5.0"})
    verdict = made.check(call(), STATE)                              # 0 used + 5.0 in flight + 5.096 > 10
    assert isinstance(verdict, Pause) and verdict.request["breaches"][0]["reserved"] == 5.0
    assert guard(row(amount=10, used=0), reserved={"cap|run-1|USD": "4.9"}).check(call(), STATE) is PROCEED
    assert guard(row(amount=10, used=0), reserved={"cap|run-1|EUR": "99", "other|run-1|USD": "99"}).check(call(), STATE) is PROCEED


def test_a_call_books_against_every_cut_budget_it_was_compared_with():
    made = guard(row(budget_id="run-cap", amount=100), row(budget_id="month-cap", scope="month", amount=500),
                 row(budget_id="soft", amount=1, mode="warn"))
    assert made.check(call(), STATE) is PROCEED
    assert made.reader.booked[0]["budgets"] == ["month-cap||USD", "run-cap|run-1|USD"]


def test_a_reader_that_cannot_reserve_is_compared_without_reservations():
    made = BudgetGuard(BudgetPolicy(reader=PlainReader(row(amount=10, used=5.0)), cut=True), emit=lambda *a: None)
    assert isinstance(made.check(call(), STATE), Pause)
    assert BudgetGuard(BudgetPolicy(reader=PlainReader(row(amount=100)), cut=True)).check(call(), STATE) is PROCEED


# --- notify_budgets is wired ---------------------------------------------------------------------------------------


def test_every_check_announces_the_alerts_through_notify_budgets_with_the_run_of_the_call():
    reader = Reader(row(amount=1000))
    made = BudgetGuard(BudgetPolicy(reader=reader, cut=True), emit=lambda *a: None)
    made.check(call(run_id="run-9"), {**STATE, "id": "run-9"})
    made.check(call(run_id=None), {**STATE, "id": "run-7"})          # a call without a run id uses the id of the state
    assert reader.asked == ["run-9", "run-7"]


def test_the_alerts_are_announced_even_when_every_budget_is_in_warn_mode_and_nothing_is_held():
    reader = Reader(row(amount=1, used=5, mode="warn"))
    made = BudgetGuard(BudgetPolicy(reader=reader, cut=False))
    assert made.check(call(), STATE) is PROCEED and reader.asked == ["run-1"]


def test_a_reader_that_fails_never_cuts_a_call_in_warn_mode(caplog):
    made = guard(raises=RuntimeError("database is locked"), cut=False)
    with caplog.at_level(logging.WARNING, logger="multiagent.budget_cut"):
        assert made.check(call(), STATE) is PROCEED
    assert any("could not be read" in record.getMessage() for record in caplog.records)


def test_a_reader_that_fails_stops_the_call_when_a_budget_is_in_cut_mode():
    with pytest.raises(RuntimeError, match="database is locked"):
        guard(raises=RuntimeError("database is locked"), cut=True).check(call(), STATE)


def test_an_answer_that_is_not_the_state_of_the_budgets_is_unreadable():
    class Odd:
        def notify_budgets(self, *, run_id=None):
            return ["not", "a", "mapping"]

    class NoRows:
        def notify_budgets(self, *, run_id=None):
            return {"emitted": []}

    for reader in (Odd(), NoRows()):
        with pytest.raises(BudgetUnavailable):
            BudgetGuard(BudgetPolicy(reader=reader, cut=True)).check(call(), STATE)
        assert BudgetGuard(BudgetPolicy(reader=reader, cut=False)).check(call(), STATE) is PROCEED


def test_without_a_usage_service_a_cut_budget_fails_closed_and_a_warning_one_goes_on():
    with pytest.raises(BudgetUnavailable):
        BudgetGuard(BudgetPolicy(reader=None, cut=True)).check(call(), STATE)
    assert BudgetGuard(BudgetPolicy(reader=None, cut=False)).check(call(), STATE) is PROCEED


# --- an approval is for one call -----------------------------------------------------------------------------------


def over() -> BudgetGuard:
    return guard(row(amount=10, used=5.0))


def test_an_approval_of_the_person_lets_exactly_that_call_through_and_is_recorded_as_released():
    made = over()
    state = {**STATE, "events": [approved(ordinal=3, retry=1)]}
    assert made.check(call(ordinal=3, retry=1), state) is PROCEED
    (kind, payload), = made.sink
    assert kind == EVENT_RELEASED
    assert (payload["approval_id"], payload["step_id"], payload["attempt"], payload["model_id"]) == ("a1", "create", 1, "paid")
    assert (payload["ordinal"], payload["retry"]) == (3, 1) and payload["estimate"]["amount"] == pytest.approx(5.096)
    assert payload["breaches"] == [KEY] and payload["estimate_amount"] == "5.096"
    assert len(made.reader.booked) == 1                              # an approved overspend is booked: the others see it


def test_the_approval_is_spent_by_the_call_it_released_so_the_next_call_is_held_again():
    made = over()
    spent = {**STATE, "events": [approved(), released()]}
    verdict = made.check(call(), spent)                              # a retry, a later call, the same call again: all held
    assert isinstance(verdict, Pause) and made.sink == []
    assert isinstance(made.check(call(ordinal=2, retry=1), spent), Pause)
    elsewhere = {**STATE, "events": [approved(), released("another-approval")]}
    assert made.check(call(), elsewhere) is PROCEED                  # spending a different approval does not spend this one


def test_one_approval_lets_one_call_through_even_if_the_same_check_is_repeated_in_one_state():
    made = over()
    events_so_far: list[dict[str, Any]] = [approved()]
    assert made.check(call(), {**STATE, "events": list(events_so_far)}) is PROCEED
    events_so_far.append({"event_type": made.sink[-1][0], "payload": made.sink[-1][1]})
    assert isinstance(made.check(call(), {**STATE, "events": list(events_so_far)}), Pause)


def test_the_oldest_unspent_approval_that_covers_the_breaches_is_the_one_spent():
    made = over()
    two = {**STATE, "events": [approved(approval_id="a1", breaches=(MONTH_KEY,)), approved(approval_id="a2")]}
    assert made.check(call(), two) is PROCEED and made.sink[0][1]["approval_id"] == "a2"
    both = {**STATE, "events": [approved(approval_id="b1"), approved(approval_id="b2")]}
    made = over()
    assert made.check(call(), both) is PROCEED and made.sink[0][1]["approval_id"] == "b1"
    assert made.check(call(), {**both, "events": both["events"] + [released("b1")]}) is PROCEED
    assert made.sink[1][1]["approval_id"] == "b2"


@pytest.mark.parametrize("other", [
    {"model_id": "other-model"}, {"step_id": "review"}, {"attempt": 2}, {"ordinal": 2}, {"retry": 1},
], ids=["other model", "other step", "other attempt", "other position", "other retry"])
def test_an_approval_covers_only_the_call_it_was_given_for(other):
    made = over()
    assert isinstance(made.check(call(**other), {**STATE, "events": [approved()]}), Pause)
    assert made.sink == []


def test_an_approval_does_not_cover_a_budget_that_was_not_in_breach_when_it_was_given():
    made = guard(row(budget_id="cap", amount=10, used=5), row(budget_id="month", scope="month", amount=1, used=1))
    verdict = made.check(call(), {**STATE, "events": [approved()]})   # the person approved "cap" only
    assert isinstance(verdict, Pause) and [b["budget_id"] for b in verdict.request["breaches"]] == ["cap", "month"]
    both = approved(breaches=(KEY, MONTH_KEY))
    assert made.check(call(), {**STATE, "events": [both]}) is PROCEED


@pytest.mark.parametrize("stale", [
    approved(breaches=("cap|run-1|None|USD|20|over_budget",)),       # the amount of the budget changed
    approved(breaches=("cap|run-1|None|EUR|10|over_budget",)),       # so did its currency
    approved(breaches=("cap|run-2|None|USD|10|over_budget",)),       # or the run it limits
    approved(estimate_amount="4.0"),                                 # the call is priced differently from what was approved
    approved(estimate_amount="5.097"),
    approved(estimate_amount=None),                                  # an approval of an unknown cost is not one of a known cost
], ids=["amount", "currency", "run", "lower estimate", "higher estimate", "unknown estimate"])
def test_an_approval_is_tied_to_the_budget_and_the_estimate_it_was_given_for(stale):
    made = over()
    assert isinstance(made.check(call(), {**STATE, "events": [stale]}), Pause)
    assert made.check(call(), {**STATE, "events": [approved(estimate_amount="5.0960")]}) is PROCEED   # same decimal, other text


def test_an_approval_is_tied_to_the_period_of_a_month_budget():
    month = row(budget_id="month", scope="month", amount=10, used=5.0, period="2026-10")
    covered = approved(breaches=("month||2026-10|USD|10|over_budget",))
    last_month = approved(breaches=("month||2026-09|USD|10|over_budget",))
    assert guard(month).check(call(), {**STATE, "events": [covered]}) is PROCEED
    assert isinstance(guard(month).check(call(), {**STATE, "events": [last_month]}), Pause)


def test_an_approval_of_an_overspend_does_not_cover_an_unknown_price():
    made = guard(row(amount=1_000_000))
    assert isinstance(made.check(call(spec("unpriced")), {**STATE, "events": [approved(model_id="unpriced")]}), Pause)


def test_an_approval_of_an_unknown_price_covers_that_one_call_and_books_nothing():
    unknown = approved(model_id="unpriced", breaches=("cap|run-1|None|USD|1000000|price_unknown",), estimate_amount=None)
    made = guard(row(amount=1_000_000))
    assert made.check(call(spec("unpriced")), {**STATE, "events": [unknown]}) is PROCEED
    assert made.sink[0][1]["estimate_amount"] is None and made.reader.booked == []
    assert isinstance(made.check(call(spec("unpriced")), {**STATE, "events": [unknown, released()]}), Pause)


def test_without_a_way_to_record_the_release_an_approval_is_never_used():
    made = BudgetGuard(BudgetPolicy(reader=Reader(row(amount=10, used=5)), cut=True), emit=None)
    assert isinstance(made.check(call(), {**STATE, "events": [approved()]}), Pause)


def test_events_without_a_usable_id_or_from_other_kinds_are_not_approvals():
    junk = [{"event_type": EVENT_APPROVED, "payload": {"step_id": "create", "attempt": 1, "model_id": "paid"}},
            {"event_type": "escalation_approved", "payload": {"approval_id": "x", "step_id": "create", "attempt": 1,
                                                              "model_id": "paid", "ordinal": 1, "retry": 0}},
            {"event_type": EVENT_APPROVED, "payload": "text"}, "text", {}]
    assert granted_approvals(junk, call()) == []
    assert isinstance(over().check(call(), {**STATE, "events": junk}), Pause)
    assert isinstance(over().check(call(), {"id": "run-1"}), Pause)  # a state without events approves nothing


def test_a_failure_to_record_the_release_stops_the_call_and_ends_its_reservation():
    def refuses(event_type, payload):
        raise RuntimeError("cannot write the event")

    reader = Reader(row(amount=10, used=5))
    made = BudgetGuard(BudgetPolicy(reader=reader, cut=True), emit=refuses)
    with pytest.raises(RuntimeError, match="cannot write"):
        made.check(call(), {**STATE, "events": [approved()]})
    assert reader.settled == ["r1"]                                  # the call did not happen: its reservation ends


# --- off by default ------------------------------------------------------------------------------------------------


def test_without_configured_budgets_there_is_no_policy_and_no_guard():
    assert Settings(_env_file=None).usage_budgets == []
    assert policy_from_settings(Settings(_env_file=None), Reader()) is None
    assert build_call_guards(GuardEnvironment(budgets=policy_from_settings(Settings(_env_file=None)))).names == ("limits", "secret")
    assert build_call_guards(GuardEnvironment()).names == ("limits", "secret")


def test_the_policy_is_cut_when_any_budget_is_in_cut_mode_by_itself_or_by_default():
    month = {"id": "m", "scope": "month", "amount": 5}
    assert policy_from_settings(Settings(_env_file=None, usage_budgets=[month]), None).cut is False
    assert policy_from_settings(Settings(_env_file=None, usage_budgets=[{**month, "mode": "cut"}])).cut is True
    assert policy_from_settings(Settings(_env_file=None, usage_budgets=[month], usage_budget_mode="cut")).cut is True
    soft = {**month, "mode": "warn"}
    assert policy_from_settings(Settings(_env_file=None, usage_budgets=[soft], usage_budget_mode="cut")).cut is False
    reader = Reader()
    assert policy_from_settings(Settings(_env_file=None, usage_budgets=[month]), reader).reader is reader


# --- in the chain --------------------------------------------------------------------------------------------------


def test_the_budget_guard_runs_last_before_the_reservation_and_a_pause_reserves_nothing():
    reserved: list[CallContext] = []
    chain = build_call_guards(GuardEnvironment(budgets=BudgetPolicy(reader=Reader(row(amount=10, used=5)), cut=True),
                                               emit=lambda *a: None), reserve=reserved.append)
    assert chain.names == ("limits", "secret", GUARD_NAME)
    assert [g.order for g in chain.guards] == [200, 240, ORDER_BUDGET]
    verdict = chain.check(call(outgoing_text="A plain request"), STATE)
    assert isinstance(verdict, Pause) and verdict.guard == GUARD_NAME and reserved == []
    ok = build_call_guards(GuardEnvironment(budgets=BudgetPolicy(reader=Reader(row(amount=999)), cut=True)),
                           reserve=reserved.append)
    assert ok.check(call(outgoing_text="A plain request"), STATE) is PROCEED and len(reserved) == 1


def test_the_budget_guard_fails_closed_cannot_be_skipped_and_the_summarizer_cannot_leave_it_out():
    made = BudgetGuard(BudgetPolicy(reader=Reader()))
    assert (made.observer, made.skippable) == (False, False)
    chain = CallGuardChain([made])
    with pytest.raises(ValueError, match="cannot be skipped"):
        chain.check(call(), STATE, skip=(GUARD_NAME,))


def test_a_limit_stops_the_call_before_the_budget_is_even_read():
    reader = Reader(row(amount=10, used=5))
    chain = build_call_guards(GuardEnvironment(budgets=BudgetPolicy(reader=reader, cut=True)))
    verdict = chain.check(call(), {**STATE, "llm_calls": 10})
    assert verdict.guard == "limits" and reader.asked == []


# --- the real engine and services ----------------------------------------------------------------------------------

CARD = pricing(0.0001, 0.0001)      # the provider answers 100 tokens in and 50 out: 0.015 per call, about 0.45 estimated


def world(tmp_path, budgets=(), *, ollama=None, gemini=None, card=CARD, **settings):
    """The services of a real system whose providers are scripted; ``local_default`` is priced with the synthetic card
    and declares the 4096 output tokens the estimate is bounded with."""
    ollama, gemini = ollama or Provider("ollama"), gemini or Provider("gemini")
    options = dict(_env_file=None, local_dir=tmp_path / "local", data_dir=tmp_path / "data", db_path=tmp_path / "data" / "multiagent.db",
                   runs_dir=tmp_path / "data" / "runs", assets_dir=tmp_path / "data" / "assets", worker_enabled=False,
                   gemini_api_key="", usage_budgets=list(budgets), gui_token_file=tmp_path / "gui-token", **settings)
    services = ApplicationServices.create(Settings(**options), adapter_overrides={"ollama": ollama, "gemini": gemini})
    system = services.system
    system.ollama, system.gemini = ollama, gemini
    if card is not None:
        system.catalog.models["local_default"] = dataclasses.replace(
            system.catalog.models["local_default"], pricing=card, max_output_tokens=4096)
    return services


def begin(services) -> str:
    return start(services.system)


def resume(services) -> None:
    assert services.system.worker.process_once()


def alerts(services) -> list[dict[str, Any]]:
    return [event for event in services.tasks.store.events(limit=500) if event["type"] == BUDGET_EVENT]


def reservations(services) -> dict[str, list[dict[str, Any]]]:
    found = {"reserved": [], "settled": []}
    for event in services.tasks.store.events(limit=5000):
        if event["type"] == RESERVED_EVENT:
            found["reserved"].append(event)
        elif event["type"] == SETTLED_EVENT:
            found["settled"].append(event)
    return found


def outstanding(services) -> list[str]:
    seen = reservations(services)
    done = {event["cause"] for event in seen["settled"]}
    return [event["cause"] for event in seen["reserved"] if event["cause"] not in done]


CUT = {"id": "cap", "scope": "run", "amount": 0.3, "mode": "cut"}


def test_a_call_that_would_pass_the_budget_waits_for_a_person_and_nothing_is_called(tmp_path):
    services = world(tmp_path, [CUT])
    run = get(services.system, begin(services))
    assert run["status"] == RunStatus.WAITING_HUMAN.value and run["waiting_reason"] == "budget_cut_approval"
    assert (run["waiting_step"], run["waiting_attempt"], run["llm_calls"]) == ("create", 1, 0)
    (paused,) = events(run, "call_paused")
    assert paused["guard"] == "budget" and paused["model_id"] == "local_default"
    breach = paused["request"]["breaches"][0]
    assert breach["budget_id"] == "cap" and breach["reason"] == REASON_OVER_BUDGET and breach["projected"] > 0.3
    assert paused["request"]["estimate"]["amount"] > 0.3 and "approve" in paused["message"]
    assert services.system.ollama.prompts == [] and services.system.gemini.prompts == []   # no paid call was made
    assert not run["error"] and "workflow_failed" not in names(run)
    assert not services.system.worker.process_once()                  # nothing approves it by itself: the run keeps waiting
    assert reservations(services)["reserved"] == []                   # and a held call reserves nothing


def test_approving_lets_exactly_the_held_call_through(tmp_path):
    services = world(tmp_path, [CUT])
    run_id = begin(services)
    queued = services.runs.approve(run_id, by="Ana", channel="gui")
    assert queued["status"] == RunStatus.QUEUED.value and queued["waiting_reason"] == ""
    resume(services)
    run = get(services.system, run_id)
    assert services.system.ollama.models == ["local_default"] and run["llm_calls"] == 1     # the one held call was made
    (approval,) = events(run, EVENT_APPROVED)
    assert (approval["step_id"], approval["attempt"], approval["model_id"], approval["by"], approval["channel"]) == (
        "create", 1, "local_default", "Ana", "gui")
    assert (approval["ordinal"], approval["retry"]) == (1, 0)
    assert approval["breaches"] == [f"cap|{run_id}|None|USD|0.3|over_budget"]
    assert approval["estimate_amount"] == events(run, "call_paused")[0]["request"]["estimate"]["exact"]
    (release,) = events(run, EVENT_RELEASED)
    assert release["approval_id"] == approval["approval_id"] and release["model_id"] == "local_default"
    assert run["status"] == RunStatus.WAITING_HUMAN.value and run["waiting_reason"] == "review"   # the step went on to its review
    assert names(run).index(EVENT_APPROVED) < names(run).index(EVENT_RELEASED)
    assert len(reservations(services)["reserved"]) == 1 and outstanding(services) == []   # booked, then ended by the record


def test_each_call_needs_its_own_approval_and_one_for_a_later_call_waits_until_the_step_reaches_it(tmp_path):
    # The first model fails twice. The step starts its router call over after every pause, so: the first call is held
    # (A1), spent, fails, and the fallback is held at position 2 (A2). The step starts over: position 1 is held again
    # (A3, a new call that costs money again) while A2 waits for position 2; A3 is spent, fails, and A2 is spent there.
    down = [ProviderUnavailable("down"), ProviderUnavailable("down")]
    services = world(tmp_path, [CUT], ollama=Provider("ollama", down))
    run_id = begin(services)
    services.runs.approve(run_id)
    resume(services)
    run = get(services.system, run_id)
    assert services.system.ollama.models == ["local_default"] and services.system.gemini.prompts == []
    assert run["status"] == RunStatus.WAITING_HUMAN.value and run["waiting_reason"] == "budget_cut_approval"
    second = events(run, "call_paused")[-1]
    assert (second["model_id"], second["ordinal"], second["request"]["reasons"]) == ("cloud_fast", 2, [REASON_PRICE_UNKNOWN])
    assert run["llm_calls"] == 1                                      # the held fallback was not booked

    services.runs.approve(run_id)                                     # A2: for the fallback, position 2
    resume(services)
    run = get(services.system, run_id)
    third = events(run, "call_paused")[-1]
    assert (third["model_id"], third["ordinal"]) == ("local_default", 1)     # A2 does not cover position 1
    assert services.system.ollama.models == ["local_default"] and run["llm_calls"] == 1

    services.runs.approve(run_id)                                     # A3: position 1 again
    resume(services)
    run = get(services.system, run_id)
    assert services.system.ollama.models == ["local_default"] * 2 and services.system.gemini.models == ["cloud_fast"]
    assert run["status"] == RunStatus.WAITING_HUMAN.value and run["waiting_reason"] == "review" and run["llm_calls"] == 3
    granted = [item["approval_id"] for item in events(run, EVENT_APPROVED)]
    spent = [(item["approval_id"], item["model_id"], item["ordinal"]) for item in events(run, EVENT_RELEASED)]
    assert len(granted) == 3 and sorted(i for i, _, _ in spent) == sorted(granted)      # every approval was spent exactly once
    assert [(model, ordinal) for _, model, ordinal in spent] == [("local_default", 1), ("local_default", 1), ("cloud_fast", 2)]
    assert outstanding(services) == []


def test_a_new_attempt_of_the_step_needs_a_new_approval(tmp_path):
    services = world(tmp_path, [CUT])
    run_id = begin(services)
    services.runs.approve(run_id)
    resume(services)
    assert get(services.system, run_id)["waiting_reason"] == "review"
    services.runs.regenerate(run_id)                                   # the person asks for the step again: attempt 2
    resume(services)
    run = get(services.system, run_id)
    assert run["waiting_reason"] == "budget_cut_approval" and run["waiting_attempt"] == 2
    assert events(run, "call_paused")[-1]["attempt"] == 2 and len(services.system.ollama.models) == 1


def test_rejecting_fails_the_run_and_the_call_is_never_made(tmp_path):
    services = world(tmp_path, [CUT])
    run_id = begin(services)
    failed = services.runs.reject(run_id, "too expensive", by="Ana", channel="gui")
    assert failed["status"] == RunStatus.FAILED.value and failed["waiting_reason"] == ""
    assert "rejected by a human: too expensive" in failed["error"] and "cap" in failed["error"]
    run = get(services.system, run_id)
    (refusal,) = events(run, EVENT_REJECTED)
    assert (refusal["feedback"], refusal["by"], refusal["channel"], refusal["model_id"]) == (
        "too expensive", "Ana", "gui", "local_default")
    assert "approval_id" not in refusal and not events(run, EVENT_APPROVED)
    assert events(run, "workflow_failed")[0]["type"] == "BudgetCutRejected"
    assert services.system.ollama.prompts == [] and run["llm_calls"] == 0


def test_a_decision_after_a_cancellation_or_a_second_decision_is_refused(tmp_path):
    services = world(tmp_path, [CUT])
    run_id = begin(services)
    services.runs.cancel(run_id)
    with pytest.raises(Exception):
        services.runs.approve(run_id)
    assert not events(get(services.system, run_id), EVENT_APPROVED)
    other = begin(services)
    services.runs.approve(other)
    with pytest.raises(Exception):                                    # it is queued now, no longer waiting for the cut
        services.runs.approve(other)
    assert len(events(get(services.system, other), EVENT_APPROVED)) == 1


def test_the_store_refuses_to_settle_a_cut_the_run_is_not_waiting_for(tmp_path):
    services = world(tmp_path, [CUT])
    run_id = begin(services)
    run = services.system.store.get_run(run_id)
    services.runs.approve(run_id)                                     # the persisted wait moves on
    with pytest.raises(InvalidStateTransition, match="changed"):
        services.system.store.finish_budget_cut(run, approve=True)


def test_a_call_below_the_budget_goes_ahead_and_the_budget_is_read_for_it(tmp_path):
    services = world(tmp_path, [{**CUT, "amount": 100}])
    run = get(services.system, begin(services))
    assert services.system.ollama.models == ["local_default"] and run["llm_calls"] == 1
    assert run["status"] == RunStatus.WAITING_HUMAN.value and run["waiting_reason"] == "review"
    assert not events(run, "call_paused") and not events(run, EVENT_APPROVED) and not events(run, EVENT_RELEASED)


def test_a_model_with_no_price_is_held_in_a_real_run_however_large_the_budget(tmp_path):
    services = world(tmp_path, [{**CUT, "amount": 1_000_000}], card=None)
    services.system.catalog.models["local_default"] = dataclasses.replace(services.system.catalog.models["local_default"],
                                                                         pricing=None)
    run = get(services.system, begin(services))
    assert run["waiting_reason"] == "budget_cut_approval" and services.system.ollama.prompts == []
    (paused,) = events(run, "call_paused")
    assert paused["request"]["reasons"] == [REASON_PRICE_UNKNOWN] and paused["request"]["estimate"]["amount"] is None


def test_a_priced_model_that_declares_no_maximum_answer_is_held_in_a_real_run(tmp_path):
    services = world(tmp_path, [{**CUT, "amount": 1_000_000}])
    spec_now = services.system.catalog.models["local_default"]
    services.system.catalog.models["local_default"] = dataclasses.replace(spec_now, max_output_tokens=None)
    run = get(services.system, begin(services))
    assert run["waiting_reason"] == "budget_cut_approval" and services.system.ollama.prompts == []
    (paused,) = events(run, "call_paused")
    assert paused["request"]["breaches"][0]["unknown_cause"] == CAUSE_OUTPUT_UNBOUNDED


def test_the_bundled_local_model_declares_a_zero_price_so_it_is_not_held(tmp_path):
    services = world(tmp_path, [{**CUT, "amount": 0.01}], card=None)    # the catalog's own local_no_charge evidence
    run = get(services.system, begin(services))
    assert services.system.ollama.models == ["local_default"] and not events(run, "call_paused")
    assert reservations(services)["reserved"] == []                   # a call that costs nothing reserves nothing


def test_budgets_in_warn_mode_never_hold_a_call_and_still_announce_their_alerts(tmp_path):
    services = world(tmp_path, [{"id": "soft", "scope": "run", "amount": 0.01}])       # warn is the default mode
    run = get(services.system, begin(services))
    assert services.system.ollama.models == ["local_default"] and not events(run, "call_paused")
    # The call cost 0.015 against 0.01: the alerts reached are announced after the call was recorded.
    found = alerts(services)
    assert sorted(item["payload"]["threshold"] for item in found) == [80.0, 95.0]
    assert {item["payload"]["budget"] for item in found} == {"soft"} and found[0]["payload"]["run_id"] == run["id"]
    assert reservations(services)["reserved"] == []                   # a warning reserves nothing


def test_notify_budgets_is_called_before_the_call_and_after_every_recorded_call(tmp_path, monkeypatch):
    services = world(tmp_path, [{**CUT, "amount": 100}])
    asked: list[Any] = []
    original = services.usage.notify_budgets

    def spy(*, run_id=None):
        asked.append((run_id, len(services.system.ollama.prompts)))   # how many calls had been made when it was asked
        return original(run_id=run_id)

    monkeypatch.setattr(services.usage, "notify_budgets", spy)
    run_id = begin(services)
    assert asked == [(run_id, 0), (run_id, 1)]                        # by the guard before the call, by the hook after it


def test_a_failing_announcement_never_touches_the_call_or_its_telemetry(tmp_path, monkeypatch):
    services = world(tmp_path, [{"id": "soft", "scope": "run", "amount": 0.01}])

    def broken(*, run_id=None):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(services.usage, "notify_budgets", broken)
    run_id = begin(services)
    run = get(services.system, run_id)
    assert services.system.ollama.models == ["local_default"] and run["waiting_reason"] == "review"
    with services.system.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) c FROM telemetry WHERE run_id=?", (run_id,)).fetchone()["c"] == 1


def test_without_budgets_nothing_changes_and_nothing_is_read_or_announced(tmp_path, monkeypatch):
    services = world(tmp_path, [])
    asked: list[Any] = []
    monkeypatch.setattr(services.usage, "notify_budgets", lambda **kw: asked.append(kw))
    engine = services.system.engine
    assert engine._budget_policy() is None
    run = get(services.system, begin(services))
    assert asked == [] and alerts(services) == [] and reservations(services) == {"reserved": [], "settled": []}
    assert run["waiting_reason"] == "review" and services.system.ollama.models == ["local_default"]
    assert not ({"call_paused", EVENT_APPROVED, EVENT_RELEASED} & set(names(run)))


def test_a_bare_engine_with_a_cut_budget_and_no_usage_service_makes_no_call(tmp_path):
    from multiagent.bootstrap import build_system

    ollama = Provider("ollama")
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", db_path=tmp_path / "data" / "multiagent.db",
                        runs_dir=tmp_path / "data" / "runs", assets_dir=tmp_path / "data" / "assets", worker_enabled=False,
                        gemini_api_key="", usage_budgets=[CUT])
    system = build_system(settings, adapter_overrides={"ollama": ollama, "gemini": Provider("gemini")})
    assert system.engine.budgets_source is None
    run = get(system, start(system))
    assert ollama.prompts == [] and run["status"] == RunStatus.FAILED.value        # fail closed: it could not read the budgets


def test_every_engine_of_the_services_is_attached_including_those_of_bundles(tmp_path):
    from test_context_compaction import WINDOW, write_bundle

    root = write_bundle(tmp_path / "bundle", window=WINDOW, assign=False)
    services = world(tmp_path / "w", [CUT])
    services._bundles["chain"] = root.resolve()
    try:
        engine = services.runs._bundle_runtime("chain").service.engine
        assert engine.budgets_source is services.usage and services.system.engine.budgets_source is services.usage
        assert engine.usage_recorder.after_record is not None and engine._budget_policy().cut is True
    finally:
        services.runs.close()


# --- two calls, one budget: the reservation is a write transaction --------------------------------------------------


def fresh_runs(services, count: int) -> list[str]:
    """``count`` queued runs that nobody processes (the budget is shared by them)."""
    return [services.system.run_service.create_social_post(SocialPostRequest(
        project_name="uso-t04", objective="Create an educational post", topic=f"topic {number}"))["id"]
        for number in range(count)]


def real_guard(services) -> BudgetGuard:
    return BudgetGuard(BudgetPolicy(reader=services.usage, cut=True), emit=lambda *a: None)


def real_call(services, run_id: str) -> tuple[CallContext, dict[str, Any]]:
    model = services.system.catalog.models["local_default"]
    return (CallContext(model_id=model.id, spec=model, run_id=run_id, step_id="create", attempt=1, ordinal=1,
                        estimated_input_tokens=1000), services.system.store.get_run(run_id))


def record_usage(services, run_id: str, *, cost: float = 0.015, success: bool = True) -> None:
    services.system.engine.usage_recorder.record(TokenUsageRecord(
        run_id=run_id, step_id="create", agent_id="writer", attempt=1, provider="ollama", model="qwen", model_digest="",
        prompt_id="p", prompt_version=1, prompt_sha256="0" * 64, brand_version=None, tokens_in=100, tokens_out=50,
        num_ctx=None, duration_ms=1, estimated_cost_usd=cost, success=success))


MONTH = {"id": "month", "scope": "month", "amount": 1.0, "mode": "cut"}    # a call is about 0.5096: one fits, two do not


def test_a_second_call_against_the_same_budget_sees_the_reservation_of_the_first(tmp_path):
    services = world(tmp_path, [MONTH])
    first, second = fresh_runs(services, 2)
    made = real_guard(services)
    assert made.check(*real_call(services, first)) is PROCEED
    verdict = made.check(*real_call(services, second))
    assert isinstance(verdict, Pause)                                 # 0.5096 reserved + 0.5096 > 1.0, though nothing is used
    (breach,) = verdict.request["breaches"]
    assert breach["used"] == 0.0 and breach["reserved"] == pytest.approx(0.5096) and breach["projected"] == pytest.approx(1.0192)
    assert len(outstanding(services)) == 1


def test_unreserved_unknown_call_in_a_real_budget_is_not_treated_as_zero(tmp_path):
    services = world(tmp_path, [{**MONTH, "amount": 10}])
    first, second = fresh_runs(services, 2)
    record = TokenUsageRecord(
        run_id=first, step_id="create", agent_id="writer", attempt=1, provider="ollama", model="qwen",
        model_digest="", prompt_id="p", prompt_version=1, prompt_sha256="0" * 64,
        brand_version=None, tokens_in=100, tokens_out=50, num_ctx=None, duration_ms=1,
        estimated_cost_usd=None, success=True)
    services.system.engine.usage_recorder.record(record)
    made = real_guard(services)
    verdict = made.check(*real_call(services, second))
    assert isinstance(verdict, Pause)
    assert verdict.request["breaches"][0]["reason"] == "past_cost_unknown"


def test_unreported_tokens_keep_the_reserved_estimate_in_the_budget(tmp_path):
    services = world(tmp_path, [MONTH])
    first, second = fresh_runs(services, 2)
    made = real_guard(services)
    assert made.check(*real_call(services, first)) is PROCEED
    services.system.engine.usage_recorder.record(TokenUsageRecord(
        run_id=first, step_id="create", agent_id="writer", attempt=1, provider="ollama", model="qwen",
        model_digest="", prompt_id="p", prompt_version=1, prompt_sha256="0" * 64,
        brand_version=None, tokens_in=None, tokens_out=None, num_ctx=None, duration_ms=1,
        estimated_cost_usd=None, success=True))
    status = services.usage.budgets()["status"][0]
    assert status["used_exact"] == pytest.approx(0.5096)
    assert status["cost_unknown_uncovered_records"] == 0
    verdict = made.check(*real_call(services, second))
    assert isinstance(verdict, Pause)
    assert verdict.request["breaches"][0]["reason"] == REASON_OVER_BUDGET


def test_warning_budget_keeps_its_known_only_total_beside_a_cut_budget(tmp_path):
    services = world(tmp_path, [MONTH, {**MONTH, "id": "advisory", "mode": "warn"}])
    (run_id,) = fresh_runs(services, 1)
    made = real_guard(services)
    assert made.check(*real_call(services, run_id)) is PROCEED
    services.system.engine.usage_recorder.record(TokenUsageRecord(
        run_id=run_id, step_id="create", agent_id="writer", attempt=1, provider="ollama", model="qwen",
        model_digest="", prompt_id="p", prompt_version=1, prompt_sha256="0" * 64,
        brand_version=None, tokens_in=None, tokens_out=None, num_ctx=None, duration_ms=1,
        estimated_cost_usd=None, success=True))
    by_id = {item["budget_id"]: item for item in services.usage.budgets()["status"]}
    assert by_id["month"]["used_exact"] == pytest.approx(0.5096)
    assert by_id["advisory"]["used_exact"] == 0


def test_new_chat_call_without_tokens_keeps_its_month_reservation(tmp_path):
    services = world(tmp_path, [MONTH])
    made = real_guard(services)
    first = call(services.system.catalog.models["local_default"], run_id=None)
    assert made.check(first, {"events": []}) is PROCEED
    services.system.engine.usage_recorder.record(TokenUsageRecord(
        run_id="gui:new-session", step_id="create", agent_id="writer", attempt=1,
        provider="ollama", model="qwen", model_digest="", prompt_id="p", prompt_version=1,
        prompt_sha256="0" * 64, brand_version=None, tokens_in=None, tokens_out=None,
        num_ctx=None, duration_ms=1, estimated_cost_usd=None, success=True))
    status = services.usage.budgets()["status"][0]
    assert status["used_exact"] == pytest.approx(0.5096)
    assert status["cost_unknown_uncovered_records"] == 0


def silent_record(services, run_id: str, *, step_id: str = "create", attempt: int = 1, provider: str = "ollama",
                  model: str = "qwen", tokens: int | None = None, error_type: str = "") -> None:
    """A call whose provider reported no tokens (some adapters write 0), so its cost is unknown."""
    services.system.engine.usage_recorder.record(TokenUsageRecord(
        run_id=run_id, step_id=step_id, agent_id="writer", attempt=attempt, provider=provider, model=model, model_digest="",
        prompt_id="p", prompt_version=1, prompt_sha256="0" * 64, brand_version=None, tokens_in=tokens, tokens_out=tokens,
        num_ctx=None, duration_ms=1, estimated_cost_usd=None, success=False, error_type=error_type))


def price_fallback(services) -> None:
    services.system.catalog.models["cloud_fast"] = dataclasses.replace(
        services.system.catalog.models["cloud_fast"], pricing=CARD, max_output_tokens=4096)


def test_a_free_local_model_that_fails_does_not_hold_the_paid_fallback(tmp_path):
    services = world(tmp_path, [{**MONTH, "amount": 1000}], card=None,
                     ollama=Provider("ollama", [ProviderUnavailable("down")]))
    price_fallback(services)
    run = get(services.system, begin(services))
    assert not events(run, "call_paused") and run["waiting_reason"] == "review"
    assert services.system.ollama.models == ["local_default"] and services.system.gemini.models == ["cloud_fast"]
    (status,) = services.usage.budgets()["status"]
    assert status["cost_unknown_records"] == 1 and status["cost_unknown_uncovered_records"] == 0
    assert status["complete"] is False                                # the page still says that a call reported nothing


def test_an_approved_model_without_a_price_that_fails_does_not_ask_forever(tmp_path):
    services = world(tmp_path, [{**MONTH, "amount": 1000}], card=None,
                     ollama=Provider("ollama", [ProviderUnavailable("down")] * 20))
    services.system.catalog.models["local_default"] = dataclasses.replace(
        services.system.catalog.models["local_default"], pricing=None)
    price_fallback(services)
    run_id = begin(services)
    assert events(get(services.system, run_id), "call_paused")[-1]["request"]["reasons"] == [REASON_PRICE_UNKNOWN]
    services.runs.approve(run_id)
    resume(services)
    run = get(services.system, run_id)
    assert run["waiting_reason"] == "review" and len(events(run, "call_paused")) == 1
    assert services.system.ollama.models == ["local_default"] and services.system.gemini.models == ["cloud_fast"]
    (other,) = fresh_runs(services, 1)
    verdict = real_guard(services).check(*real_call(services, other))
    assert isinstance(verdict, Pause)                                 # another job was not told: it is asked
    assert [item["unknown_count"] for item in verdict.request["breaches"] if item["reason"] == "past_cost_unknown"] == [1]


def test_one_yes_is_enough_for_a_job_whose_first_model_fails(tmp_path):
    services = world(tmp_path, [{**MONTH, "amount": 1000}], ollama=Provider("ollama", [ProviderUnavailable("down")]))
    price_fallback(services)
    (other,) = fresh_runs(services, 1)
    silent_record(services, other)                                    # an earlier call of another job has an unknown cost
    services.runs.cancel(other)
    run_id = begin(services)
    held = get(services.system, run_id)
    (paused,) = events(held, "call_paused")
    assert paused["request"]["reasons"] == ["past_cost_unknown"]
    (said,) = build_thread(services, held)["entries"][-1]["budget_breaches"]         # what the page is told of this pause
    assert (said["scope"], said["reason"], said["unknown_count"], said["amount"]) == ("month", "past_cost_unknown", 1, 1000)
    services.runs.approve(run_id)
    resume(services)
    run = get(services.system, run_id)
    assert len(events(run, "call_paused")) == 1 and run["waiting_reason"] == "review"
    assert services.system.gemini.models == ["cloud_fast"]


class Silent(Provider):
    """Answers, but says nothing of its usage (0, as the adapters write it), and the answer fails the check of the step."""

    def generate_structured(self, *, spec, prompt, output_schema, requires_web=False, effort=None):
        self.models.append(spec.id)
        parsed = ContentOutput(title="T", hook="A hook long enough for contract validation", hashtags=[], cta="CTA",
                               body="A body long enough to validate the structured contract correctly.", source_urls_used=[])
        return LLMResponse(parsed, parsed.model_dump_json(), self.provider, spec.model)


def test_an_answer_with_no_usage_keeps_its_estimate_and_lets_the_fallback_go_ahead(tmp_path):
    services = world(tmp_path, [{**MONTH, "amount": 1000}], ollama=Silent("ollama"))
    price_fallback(services)
    run = get(services.system, begin(services))
    assert not events(run, "call_paused") and run["waiting_reason"] == "review"
    assert services.system.ollama.models == ["local_default"] and services.system.gemini.models == ["cloud_fast"]
    (status,) = services.usage.budgets()["status"]
    assert status["cost_unknown_uncovered_records"] == 0 and status["used_estimated"] > 0.4
    assert status["cost_unknown_reasons"] == {"tokens_not_reported": 1}


@pytest.mark.parametrize("run_id,step_id", [(None, "gui:new-session:1"), (None, "planning:propose:1")])
def test_a_call_outside_a_run_that_says_0_tokens_keeps_its_estimate_too(tmp_path, run_id, step_id):
    services = world(tmp_path, [{**MONTH, "amount": 1000}])
    made, model = real_guard(services), services.system.catalog.models["local_default"]
    assert made.check(call(model, run_id=run_id, step_id=step_id), {}) is PROCEED
    silent_record(services, step_id.rpartition(":")[0], step_id=step_id, tokens=0)
    (status,) = services.usage.budgets()["status"]
    assert status["cost_unknown_uncovered_records"] == 0 and status["used_estimated"] == pytest.approx(0.5096)
    assert made.check(call(model, run_id=run_id, step_id=step_id[:-1] + "2"), {}) is PROCEED


@pytest.mark.parametrize("error,charged", [
    (AuthenticationError("no key"), False), (QuotaExceeded("spent"), False), (RateLimitExceeded("slow down"), False),
    (ModelUnavailable("retired"), False), (ProviderRequestError("bad request"), False), (ProviderRefused("off"), False),
    (ContextBudgetError("the prompt does not fit"), False), (LimitAfterFailure("spent"), True), (ProviderUnavailable("the connection was lost"), True), (StructuredOutputError("not the schema"), True)])
def test_a_call_the_provider_refused_costs_nothing_and_one_that_may_have_been_charged_keeps_its_estimate(tmp_path, error, charged):
    services = world(tmp_path, [{**MONTH, "amount": 1000}], ollama=Provider("ollama", [error] * 20))
    price_fallback(services)
    run = get(services.system, begin(services))
    assert not events(run, "call_paused") and run["waiting_reason"] == "review"
    assert services.system.gemini.models == ["cloud_fast"] and outstanding(services) == []
    (status,) = services.usage.budgets()["status"]
    assert (status["used_estimated"] > 0.4) is charged
    assert status["cost_unknown_uncovered_records"] == 0 and status["cost_unknown_records"] >= 1


def test_the_reservation_of_a_refused_call_never_answers_for_another_call_of_the_attempt(tmp_path):
    services = world(tmp_path, [{**MONTH, "amount": 1000}])
    (run_id,) = fresh_runs(services, 1)
    silent_record(services, run_id)                                          # nobody knows what this one cost
    yes = approved(breaches=("month||" + services.usage.budgets()["status"][0]["period"] + "|USD|1000|past_cost_unknown|1",),
                   model_id="local_default")
    held, state = real_call(services, run_id)
    assert real_guard(services).check(held, {**state, "events": [yes]}) is PROCEED
    silent_record(services, run_id, error_type="AuthenticationError")
    (status,) = services.usage.budgets()["status"]
    assert status["cost_unknown_uncovered_records"] == 1 and status["used_exact"] == 0


@pytest.mark.parametrize("status,refused", [(400, True), (401, True), (403, True), (404, True), (429, True),
                                            (408, False), (500, False), (503, False), (None, False)])
def test_the_openai_adapter_tells_a_refusal_from_a_failure_nobody_knows_the_cost_of(tmp_path, status, refused):
    class Failure(Exception):
        status_code = status

    def parse(**_):
        raise Failure("no")
    settings = Settings(_env_file=None, data_dir=tmp_path, openai_enabled=True, openai_api_key="")
    for client, expected in ((SimpleNamespace(responses=SimpleNamespace(parse=parse)), refused), (None, True)):   # and with no key
        with pytest.raises(ProviderUnavailable) as raised:
            OpenAIAdapter(settings, client=client).generate_structured(spec=PAID, prompt="x", output_schema=ContentOutput)
        assert (type(raised.value) is ProviderRefused) is expected


def answer_of(status: int, text: str) -> httpx.Response:
    if status == 200:                        # an answer the SDK cannot read, for example from a proxy in between
        return httpx.Response(200, text=text)
    headers = {"location": "https://gateway.invalid/v1"} if status == 308 else {"retry-after": "7"} if status == 429 else {}
    return httpx.Response(status, json={"error": {"code": status, "message": text}}, headers=headers)


@pytest.mark.parametrize("provider", ["gemini", "openai"])
@pytest.mark.parametrize("answers,refused", [
    ([(429, "slow down")], True), ([(401, "bad key")], True), ([(429, "slow down"), (401, "bad key")], True),
    ([(308, "moved"), (401, "bad key")], True), ([(308, "moved"), (500, "broken"), (401, "bad key")], False),
    ([(500, "broken"), (429, "slow down")], False), ([(503, "broken"), (401, "bad key")], False),
    ([httpx.ReadTimeout("late"), (429, "slow down")], False),
    ([(500, "Internal error. Request 7f3a-4291")], False), ([(503, "could not check the quota")], False),
    ([(500, "shard 403")], False), ([(408, "Request 4291 timed out")], False), ([(200, "about a quota")], False)])
def test_a_call_the_sdk_repeated_is_refused_only_when_every_try_was(tmp_path, monkeypatch, provider, answers, refused):
    sent: list[str] = []
    script = answers

    def handle(_transport, request):
        answer = script[min(len(sent), len(script) - 1)]
        sent.append(request.url.path)
        if isinstance(answer, Exception):
            raise answer
        response = answer_of(*answer)
        response.request = request
        return response
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(model_checks, "_gemini", dict(model_checks._gemini))
    settings = Settings(_env_file=None, local_dir=tmp_path, gemini_api_key="synthetic", openai_enabled=True, openai_api_key="synthetic")
    adapter = {"gemini": GeminiAdapter, "openai": OpenAIAdapter}[provider](settings)
    for script, expected in ((answers, refused), ([(401, "bad key")], True)):      # the count starts again with each call
        sent.clear()
        with pytest.raises(Exception) as raised:
            adapter.generate_structured(spec=PAID, prompt="x", output_schema=ContentOutput)
        assert (type(raised.value).__name__ in _REFUSED_ERRORS) is expected
        # A limit is still told as a limit, with its reset, but not one that is only read in the words of another failure.
        limit = provider == "gemini" and len(script) > 1 and script[-1][0] == 429 and len(sent) > 1
        assert expected or type(raised.value) is (LimitAfterFailure if limit else ProviderUnavailable)
        assert not limit or raised.value.retry_at is not None
        if script[0] == (500, "broken"):
            assert len(sent) > 1             # the SDK still repeats a failure that may pass


def test_an_open_reservation_does_not_hide_an_earlier_unknown_call_of_the_same_attempt(tmp_path):
    services = world(tmp_path, [{**MONTH, "amount": 1000}])
    first, second = fresh_runs(services, 2)
    silent_record(services, first)                                           # its first model had no reservation
    (before,) = services.usage.budgets()["status"]
    yes = approved(breaches=(f"month||{before['period']}|USD|1000|past_cost_unknown|1",), ordinal=2, model_id="other")
    held, state = real_call(services, first)
    assert real_guard(services).check(held, {**state, "events": [yes]}) is PROCEED          # its fallback is being answered
    (booked,) = reservations(services)["reserved"]
    with services.tasks.store.db.connect() as conn:
        (record_id,) = conn.execute("SELECT id FROM telemetry").fetchone()
    for moment in (None, booked["created_at"]):                              # also when both carry the same time
        if moment is not None:
            moved(services, "telemetry", "created_at", "id", record_id, moment)
        assert services.usage.budgets()["status"][0]["cost_unknown_uncovered_records"] == 1
        assert isinstance(real_guard(services).check(*real_call(services, second)), Pause)


@pytest.mark.parametrize("provider", ["external", "human", "fake"])
def test_an_answer_nobody_charged_for_is_not_a_paid_call(tmp_path, provider):
    services = world(tmp_path, [{**MONTH, "amount": 1000}])
    first, second = fresh_runs(services, 2)
    silent_record(services, first, provider=provider, model="fixture" if provider == "fake" else "another app",
                  tokens=10 if provider == "fake" else None)          # Mock mode says tokens, and nobody was called
    (status,) = services.usage.budgets()["status"]
    assert status["cost_unknown_records"] == 1 and status["cost_unknown_uncovered_records"] == 0
    assert real_guard(services).check(*real_call(services, second)) is PROCEED


def test_a_model_is_free_only_while_every_entry_of_the_catalog_says_so(tmp_path):
    services = world(tmp_path, [{**MONTH, "amount": 1000}], card=None)
    (run_id,) = fresh_runs(services, 1)
    free = services.system.catalog.models["local_default"]
    silent_record(services, run_id, model=free.model)
    count = lambda: services.usage.budgets()["status"][0]["cost_unknown_uncovered_records"]      # noqa: E731
    assert count() == 0
    services.system.catalog.models["same_name"] = dataclasses.replace(free, id="same_name", pricing=CARD)
    assert count() == 1
    services.system.catalog.models["same_name"] = dataclasses.replace(free, id="same_name", pricing=None)
    assert count() == 1
    del services.system.catalog.models["same_name"]
    silent_record(services, run_id, model="a name the catalog does not have")
    assert count() == 1


def test_a_planning_draft_that_reports_no_tokens_ends_its_reservation_and_keeps_it_as_used(tmp_path):
    from multiagent.planning.model import _USAGE_ID
    services = world(tmp_path, [MONTH])
    made = real_guard(services)
    model = services.system.catalog.models["local_default"]
    assert made.check(call(model, run_id=None, step_id=f"{_USAGE_ID}:1"), {}) is PROCEED
    silent_record(services, _USAGE_ID, step_id=f"{_USAGE_ID}:1")
    (status,) = services.usage.budgets()["status"]
    assert outstanding(services) == [] and status["used_exact"] == pytest.approx(0.5096)
    assert status["cost_unknown_uncovered_records"] == 0


def test_a_call_already_recorded_whose_reservation_is_still_open_is_counted_once_and_holds_nobody(tmp_path, monkeypatch):
    services = world(tmp_path, [{**MONTH, "amount": 1000}])
    first, second = fresh_runs(services, 2)
    made, settle, seen = real_guard(services), services.usage._settle_call, []
    assert made.check(*real_call(services, first)) is PROCEED
    booked = datetime.now(timezone.utc)
    # A call takes longer than the millisecond the saved times are read with (the clock of Linux moves every microsecond).
    while datetime.now(timezone.utc) < booked + timedelta(milliseconds=2):
        pass

    def between(*args, **kwargs):          # another job is checked after the record and before the reservation ends
        seen.append((services.usage.budgets()["status"][0]["used_exact"], made.check(*real_call(services, second))))
        return settle(*args, **kwargs)
    monkeypatch.setattr(services.usage, "_settle_call", between)
    silent_record(services, first)
    assert seen == [(0.0, PROCEED)]                                   # the open reservation already counts apart
    monkeypatch.undo()
    assert services.usage.budgets()["status"][0]["used_exact"] == pytest.approx(0.5096)


def moved(services, table: str, column: str, where: str, value: Any, moment: str) -> None:
    with services.tasks.store.db.connect() as conn:
        conn.execute(f"UPDATE {table} SET {column} = ? WHERE {where} = ?", (moment, value))
        conn.commit()


def test_the_estimate_kept_for_a_call_of_last_month_is_not_the_one_of_this_month(tmp_path):
    services = world(tmp_path, [{**MONTH, "amount": 100}])
    (run_id,) = fresh_runs(services, 1)
    made = real_guard(services)
    before, now = real_call(services, run_id)[0].with_fields(estimated_input_tokens=40_000), real_call(services, run_id)[0]
    state = services.system.store.get_run(run_id)
    last_month = (datetime.fromisoformat(services.usage.budgets()["month"]["since"]) - timedelta(minutes=5)).isoformat()
    assert made.check(before, state) is PROCEED
    silent_record(services, run_id)
    with services.tasks.store.db.connect() as conn:
        (record_id,) = conn.execute("SELECT id FROM telemetry").fetchone()
    moved(services, "telemetry", "created_at", "id", record_id, last_month)
    moved(services, "team_events", "created_at", "type", SETTLED_EVENT, last_month)
    assert made.check(now, state) is PROCEED
    silent_record(services, run_id)
    assert services.usage.budgets()["status"][0]["used_exact"] == pytest.approx(0.5096)


def test_two_calls_of_one_attempt_keep_the_largest_estimate_first(tmp_path):
    services = world(tmp_path, [{**MONTH, "amount": 100}])
    (run_id,) = fresh_runs(services, 1)
    made, state = real_guard(services), services.system.store.get_run(run_id)
    small = real_call(services, run_id)[0]
    for held in (small, small.with_fields(estimated_input_tokens=40_000, ordinal=2)):
        assert made.check(held, state) is PROCEED
        silent_record(services, run_id)
    with services.tasks.store.db.connect() as conn:
        conn.execute("DELETE FROM telemetry WHERE id = (SELECT MIN(id) FROM telemetry)")
        conn.commit()
    (status,) = services.usage.budgets()["status"]
    assert status["used_exact"] == pytest.approx(4.4096) and status["used_estimated"] == pytest.approx(4.4096)


def test_a_reservation_ended_before_this_release_also_answers_for_its_call(tmp_path):
    services = world(tmp_path, [MONTH])
    (run_id,) = fresh_runs(services, 1)
    assert real_guard(services).check(*real_call(services, run_id)) is PROCEED
    silent_record(services, run_id)
    with services.tasks.store.db.connect() as conn:                   # the event as earlier versions wrote it
        conn.execute("UPDATE team_events SET payload_json = ? WHERE type = ?",
                     (json.dumps({"run_id": run_id, "reason": "recorded"}), SETTLED_EVENT))
        conn.commit()
    (status,) = services.usage.budgets()["status"]
    assert status["used_exact"] == pytest.approx(0.5096) and status["cost_unknown_uncovered_records"] == 0


def test_a_cancelled_reservation_never_answers_for_an_unknown_call(tmp_path):
    services = world(tmp_path, [MONTH])
    (run_id,) = fresh_runs(services, 1)
    assert real_guard(services).check(*real_call(services, run_id)) is PROCEED
    assert services.usage.settle(outstanding(services)[0])
    silent_record(services, run_id)
    (status,) = services.usage.budgets()["status"]
    assert status["used_exact"] == 0 and status["cost_unknown_uncovered_records"] == 1


def test_a_budget_turned_to_warn_shows_only_the_known_cost_also_beside_a_cut_one(tmp_path):
    services = world(tmp_path, [MONTH, {**MONTH, "id": "other", "amount": 1000}])
    (run_id,) = fresh_runs(services, 1)
    assert real_guard(services).check(*real_call(services, run_id)) is PROCEED
    silent_record(services, run_id)
    services.settings.usage_budgets = [UsageBudget(**{**MONTH, "mode": "warn"}), UsageBudget(**{**MONTH, "id": "other", "amount": 1000})]
    used = {item["budget_id"]: (item["used_exact"], item["used_estimated"]) for item in services.usage.budgets()["status"]}
    assert used["month"] == (0.0, 0.0) and used["other"] == (pytest.approx(0.5096), pytest.approx(0.5096))


def test_the_kept_estimates_are_read_only_when_a_cut_budget_has_a_call_without_tokens(tmp_path, monkeypatch):
    services = world(tmp_path, [MONTH])
    (run_id,) = fresh_runs(services, 1)
    monkeypatch.setattr(services.usage, "_kept_estimates", lambda *a, **k: pytest.fail("nothing to look up"))
    assert real_guard(services).check(*real_call(services, run_id)) is PROCEED
    record_usage(services, run_id)
    assert services.usage.budgets()["status"][0]["used_exact"] == pytest.approx(0.015)


def test_the_row_of_a_run_says_which_of_its_own_calls_have_an_unknown_cost(tmp_path):
    services = world(tmp_path, [{**MONTH, "amount": 1000}])
    first, second = fresh_runs(services, 2)
    silent_record(services, first)
    silent_record(services, second, attempt=2)
    (status,) = services.usage.budgets(run_id=second)["status"]
    assert status["cost_unknown_uncovered_records"] == 2
    assert status["own_unknown_calls"] == [{"step_id": "create", "attempt": 2, "records": 1}]
    assert "own_unknown_calls" not in services.usage.budgets()["status"][0]


def test_the_real_usage_of_the_first_call_replaces_its_reservation(tmp_path):
    services = world(tmp_path, [MONTH])
    first, second = fresh_runs(services, 2)
    made = real_guard(services)
    assert made.check(*real_call(services, first)) is PROCEED
    record_usage(services, first)                                     # the call finished: 0.015 used, the reservation ends
    assert outstanding(services) == [] and len(reservations(services)["settled"]) == 1
    assert made.check(*real_call(services, second)) is PROCEED        # 0.015 used + 0.5096 fits


def test_a_failed_call_ends_its_reservation_too(tmp_path):
    services = world(tmp_path, [MONTH])
    first, second = fresh_runs(services, 2)
    made = real_guard(services)
    assert made.check(*real_call(services, first)) is PROCEED
    record_usage(services, first, cost=0.0, success=False)
    assert outstanding(services) == []
    assert made.check(*real_call(services, second)) is PROCEED


def test_a_record_ends_the_latest_reservation_of_its_run_and_leaves_a_stale_one_to_expire(tmp_path):
    services = world(tmp_path, [{**MONTH, "amount": 100}])
    (run_id,) = fresh_runs(services, 1)
    made = real_guard(services)
    assert made.check(*real_call(services, run_id)) is PROCEED        # the process died after this: it never recorded
    assert made.check(*real_call(services, run_id)) is PROCEED        # the same step again after the restart
    stale, latest = outstanding(services)
    record_usage(services, run_id)
    assert outstanding(services) == [stale]


def test_a_failing_provider_in_a_real_run_ends_the_reservation_of_every_call(tmp_path):
    down = [ProviderUnavailable("down")]
    services = world(tmp_path, [{**CUT, "amount": 100}], ollama=Provider("ollama", down))
    run = get(services.system, begin(services))                       # the local call fails; the unpriced fallback is held
    assert services.system.ollama.models == ["local_default"] and run["waiting_reason"] == "budget_cut_approval"
    assert len(reservations(services)["reserved"]) == 1 and outstanding(services) == []


def test_a_reservation_nobody_settled_stops_counting_after_its_time_to_live(tmp_path):
    services = world(tmp_path, [MONTH])
    first, second = fresh_runs(services, 2)
    made = real_guard(services)
    assert made.check(*real_call(services, first)) is PROCEED         # the process "dies" here: nothing is ever recorded
    assert isinstance(made.check(*real_call(services, second)), Pause)
    [reserved] = reservations(services)["reserved"]
    made_at = datetime.fromisoformat(reserved["created_at"])
    services.usage.clock = lambda: made_at + timedelta(minutes=16)
    assert made.check(*real_call(services, second)) is PROCEED
    assert len(reservations(services)["reserved"]) == 2               # the expired one stays in the log, only it stopped counting


def test_calls_that_run_at_the_same_time_cannot_pass_together(tmp_path):
    # The lock is the write lock of the system database, where every reservation lives (those of bundle runs too), so it
    # holds across threads and across processes that share that file. Known limit: two installations with different
    # system databases are two ledgers.
    services = world(tmp_path, [MONTH])
    count = 8
    runs = fresh_runs(services, count)
    made = real_guard(services)
    barrier = threading.Barrier(count)
    verdicts: list[Any] = [None] * count
    failures: list[BaseException] = []

    def work(slot: int) -> None:
        try:
            invocation = real_call(services, runs[slot])
            barrier.wait(timeout=30)
            verdicts[slot] = made.check(*invocation)
        except BaseException as exc:      # noqa: BLE001 - reported to the test below
            failures.append(exc)

    threads = [threading.Thread(target=work, args=(slot,)) for slot in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not failures, failures
    assert sum(1 for verdict in verdicts if verdict is PROCEED) == 1       # 1.0 fits one call of 0.5096, not two
    assert sum(1 for verdict in verdicts if isinstance(verdict, Pause)) == count - 1
    assert len(reservations(services)["reserved"]) == 1


def test_the_budget_rows_carry_the_consumption_unrounded_next_to_the_displayed_one(tmp_path):
    services = world(tmp_path, [{"id": "tight", "scope": "month", "amount": 1.0000001, "mode": "cut"}])
    (run_id,) = fresh_runs(services, 1)
    record_usage(services, run_id, cost=1.0000004)
    (found,) = services.usage.budgets()["status"]
    assert found["used"] == 1.0 and found["used_exact"] == 1.0000004     # six decimals for the eye, the whole sum to decide
    made = real_guard(services)
    assert isinstance(made.check(*real_call(services, run_id)), Pause)


# --- who may approve a spend ----------------------------------------------------------------------------------------


START_CODE = "synthetic-start-code"


@pytest.fixture
def web(tmp_path):
    services = world(tmp_path, [CUT])
    token = ensure_token(services.settings.gui_token_file)
    app = create_app(services=services)
    app.state.approval_sessions.bootstrap_code = START_CODE      # SEC-T06: a synthetic approvals session for the click
    with TestClient(app, base_url="http://localhost") as client:
        yield SimpleNamespace(client=client, services=services, token=token, tmp_path=tmp_path)
    services.runs.close()


def bearer(web) -> dict[str, str]:
    return {"Authorization": f"Bearer {web.token}"}


def click(web, details: dict[str, Any]) -> None:
    """The person's click on the run's card (SEC-T06): the approvals session of this browser, a challenge and the decision."""
    assert web.client.post("/gui/api/approvals/session", json={"code": START_CODE}, headers=bearer(web)).status_code == 200
    base = f"/gui/api/approvals/{details['approval_id']}"
    challenge = web.client.post(base + "/challenge", json={}, headers=bearer(web))
    assert challenge.status_code == 200 and challenge.json()["sha256"] == details["sha256"], challenge.text
    decided = web.client.post(base + "/decision", json={"code": challenge.json()["code"], "decision": "approve"},
                              headers=bearer(web))
    assert decided.status_code == 200, decided.text


def test_the_unauthenticated_api_cannot_approve_a_budget_cut(web):
    run_id = begin(web.services)
    response = web.client.post(f"/api/v1/runs/{run_id}/approve")
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_state" and detail["details"]["reason"] == "person_required"
    run = get(web.services.system, run_id)
    assert run["status"] == RunStatus.WAITING_HUMAN.value and run["waiting_reason"] == "budget_cut_approval"
    assert not events(run, EVENT_APPROVED) and web.services.system.ollama.prompts == []   # nothing was approved or spent
    assert not web.services.system.worker.process_once()


def test_the_unauthenticated_api_can_still_reject_a_budget_cut_because_that_spends_nothing(web):
    run_id = begin(web.services)
    response = web.client.post(f"/api/v1/runs/{run_id}/reject", json={"feedback": "no"})
    assert response.status_code == 200 and response.json()["status"] == RunStatus.FAILED.value
    assert len(events(get(web.services.system, run_id), EVENT_REJECTED)) == 1


def test_the_gui_approves_a_budget_cut_only_with_the_persons_click(web):
    """SEC-T06 (the person's decision of 2026-12-07: «Sí, también con clic»): the token alone asks for the click."""
    run_id = begin(web.services)
    path = f"/gui/api/runs/{run_id}/approve"
    assert web.client.post(path, json={}).status_code == 401                            # no token, no approval
    assert web.client.post(path, json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    asked = web.client.post(path, json={}, headers=bearer(web))
    assert asked.status_code == 409, asked.text
    details = asked.json()["detail"]["details"]
    assert details["reason"] == "user_click_required" and details["cause"] == "run_card_click" and details["approval_id"]
    run = get(web.services.system, run_id)
    assert run["status"] == RunStatus.WAITING_HUMAN.value and run["waiting_reason"] == "budget_cut_approval"
    assert not events(run, EVENT_APPROVED) and web.services.system.ollama.prompts == []   # nothing was approved or spent
    click(web, details)
    response = web.client.post(path, json={"approval_id": details["approval_id"]}, headers=bearer(web))
    assert response.status_code == 200, response.text
    assert get(web.services.system, run_id)["status"] == RunStatus.QUEUED.value
    assert web.services.user_approvals.peek(details["approval_id"])["state"] == "consumed"
    assert web.services.user_approvals.peek(details["approval_id"])["destination"] == {
        "run_id": run_id, "wait": "budget_cut_approval", "permission_request_id": ""}
    resume(web.services)
    run = get(web.services.system, run_id)
    (approval,) = events(run, EVENT_APPROVED)
    assert approval["channel"] == "gui" and web.services.system.ollama.models == ["local_default"]
    assert len(events(run, EVENT_RELEASED)) == 1


def test_a_click_for_one_held_call_does_not_approve_the_next_one(web):
    run_id = begin(web.services)
    path = f"/gui/api/runs/{run_id}/approve"
    details = web.client.post(path, json={}, headers=bearer(web)).json()["detail"]["details"]
    click(web, details)
    run = get(web.services.system, run_id)
    # the same step and attempt holds another call before the approval is used: the click named the earlier hold
    web.services.system.store.db.log_event(run_id, "call_paused", {**events(run, "call_paused")[-1]})
    refused = web.client.post(path, json={"approval_id": details["approval_id"]}, headers=bearer(web))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["details"]["cause"] == "approval_not_valid"
    assert get(web.services.system, run_id)["waiting_reason"] == "budget_cut_approval"
    assert not events(get(web.services.system, run_id), EVENT_APPROVED)


def test_a_normal_review_is_still_approved_with_the_gui_token_alone(web):
    other = world(web.tmp_path / "other", [{**CUT, "amount": 100}])
    token = ensure_token(other.settings.gui_token_file)
    run_id = begin(other)
    assert get(other.system, run_id)["waiting_reason"] == "review"
    with TestClient(create_app(services=other), base_url="http://localhost") as client:
        response = client.post(f"/gui/api/runs/{run_id}/approve", json={}, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    assert get(other.system, run_id)["waiting_reason"] != "review" or get(other.system, run_id)["status"] != "waiting_human"
    other.runs.close()


def test_the_command_line_does_not_approve_a_budget_cut_nor_look_for_the_token(web, monkeypatch, capsys):
    import multiagent.gui.token as token_module

    def refuse(*args, **kwargs):
        raise AssertionError("the command line read the GUI token")

    run_id = begin(web.services)
    monkeypatch.setattr(cli, "api_client", lambda: contextlib.nullcontext(web.client))
    monkeypatch.setattr(cli, "get_settings", lambda: web.services.settings)
    monkeypatch.setattr(token_module, "read_token", refuse)
    with pytest.raises(RuntimeError, match="user_click_required: approve it in the GUI, on the run's card"):
        cli.cmd_approve(SimpleNamespace(run_id=run_id))
    with pytest.raises(SystemExit) as failed:
        cli.main(["approve", run_id])
    assert failed.value.code == 1
    assert capsys.readouterr().err.startswith("ERROR: user_click_required: ")
    run = get(web.services.system, run_id)
    assert run["waiting_reason"] == "budget_cut_approval" and not events(run, EVENT_APPROVED)


def test_every_other_wait_is_approved_through_the_unauthenticated_route_as_before(web):
    other = world(web.tmp_path / "other", [{**CUT, "amount": 100}])
    run_id = begin(other)
    assert get(other.system, run_id)["waiting_reason"] == "review"
    approved_run = other.runs.approve(run_id, recorded_only=True)     # what /api/v1 does for a step under review
    assert approved_run["status"] != RunStatus.WAITING_HUMAN.value or approved_run["waiting_reason"] != "review"
    other.runs.close()


def test_the_service_refuses_an_unauthenticated_approval_of_a_cut_in_the_call_itself(web):
    run_id = begin(web.services)
    with pytest.raises(Exception) as caught:
        web.services.runs.approve(run_id, recorded_only=True)
    assert getattr(caught.value, "details", {}).get("reason") == "person_required"
    assert get(web.services.system, run_id)["waiting_reason"] == "budget_cut_approval"
