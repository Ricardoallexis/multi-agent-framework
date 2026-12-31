# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""An office asks Antigravity for a text with little quota left, through the real launch and a simulated program."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager

import anyio
import pytest

from multiagent.gui import STATIC_DIR
from multiagent.services.app_draft import AppDraftServices
from multiagent.services.quota_groups import models_quota
from test_executor_antigravity import MODEL, service_run, week_over
from test_ofa_t17 import needs_node, node
from test_ofa_t19 import ROWS
from test_orq_t71b import world  # noqa: F401 - the shared world of the fixture below
from test_orq_t73a_backend import agy, pause_of, result  # noqa: F401
from test_orq_t79 import two_quotas


@pytest.mark.parametrize("left,accepted,reason,floor,starts", [
    (12, False, "low_quota", "quota_below_launch_floor", 0),
    (12, True, "", None, 1),
    (8, False, "low_quota", "quota_below_pause_floor", 0),
    (0, True, "limit_reached", None, 0),
    (40, False, "", None, 1),
])
def test_the_reason_is_true_and_only_the_person_starts_it_with_little_quota(agy, left, accepted, reason, floor, starts):
    agy.fake_agy.set(usage={"stdout": two_quotas(left, 100)}, run=service_run(result()))
    runner, clicks, before = AppDraftServices(agy.services), [], len(agy.fake_agy.runs())

    @asynccontextmanager
    async def click(fields):
        clicks.append(fields)
        yield

    async def go():
        return await runner.run(click=click, executor_id="antigravity_cli", model=MODEL, fingerprint="f" * 64, payload="PERSON_INPUTS: hi",
                                objective="Write", title="Office area draft", group_prefix="OfficeStep-", timeout_seconds=30,
                                accept_quota_warning=accepted)

    answer = anyio.run(go)
    assert answer["reason"] == reason and (answer.get("limit") or {}).get("reason") == floor
    assert len(agy.fake_agy.runs()) - before == starts
    assert clicks[0].get("accept_quota_warning", False) is accepted           # the click covers it, and only then says it
    if left == 12:
        assert pause_of(agy) is None                                        # with 10 to 15 % left nothing is paused


def test_a_model_of_a_spent_group_says_so_and_the_other_group_still_works(agy):
    agy.fake_agy.set(usage={"stdout": week_over()}, run=service_run(result()))
    runner, before = AppDraftServices(agy.services), len(agy.fake_agy.runs())

    def ask(model):
        return runner._one("antigravity_cli", model, "PERSON_INPUTS: hi", "Write", "Office area draft", "OfficeStep-", 30, None, None)

    for model in ("claude-opus-5-5-high", None):
        answer = ask(model)
        assert (answer["reason"], answer["limit"]["reason"]) == ("limit_reached", "quota_group_spent"), model
    assert len(agy.fake_agy.runs()) == before and pause_of(agy) is None          # nothing started and nothing is paused
    assert ask(MODEL)["reason"] == "" and len(agy.fake_agy.runs()) == before + 1


@needs_node
def test_the_office_offers_another_model_when_only_one_group_is_spent():
    out = node(ROWS + """
      const step = await import(MODEL_JS), limit = { code: "limit_reached", resets_at: null, reason: "quota_group_spent" }, said = {};
      for (const lang of ["en", "es"]) { i.setLanguage(lang); said[lang] = step.reasonView("limit_reached", { app: "Antigravity", area: "", officeId: "o", limit }).text; }
      console.log(JSON.stringify(said));
    """.replace("MODEL_JS", json.dumps((STATIC_DIR / "js" / "office-step-model.js").as_uri())))
    assert "Choose a model with usage left" in out["en"] and "Elige un modelo que tenga cuota" in out["es"] and "Antigravity" in out["es"]


# --- USO-T20 (screens): in an office, the quota is the one of the model that will do the work -------------------------

AGY_MODELS = ["gemini-4-argon-high", "gemini-3-flash", "claude-opus-5-5-high"]


def option(gemini, others, argon=None, app="antigravity_cli", models=AGY_MODELS, groups=("Gemini Models", "Claude and GPT models", "Gemini 4 Argon")):
    """The row of an app in ``GET /composer/options``, with what is used of each quota."""
    first, second, own = groups
    windows = [{"window": "weekly", "group": first, "used_percent": gemini, "resets_at": "2030-01-05T07:00:00Z"},
               {"window": "weekly", "group": second, "used_percent": others, "resets_at": "2030-01-05T07:00:00Z"},
               *([] if argon is None else [{"window": "model_weekly", "group": own, "used_percent": argon, "resets_at": None}])]
    row = {"id": app, "quota": {"windows": windows, "launch_floor_remaining_percent": 15.0, "pause_floor_remaining_percent": 10.0}}
    return {**row, "kind": "app", "enabled": True, "available": True, "selectable": True, "models": models, "efforts": [], "warning": None,
            "model_quota": models_quota(row, models)}


@needs_node
def test_the_office_reads_the_quota_of_the_chosen_model():
    out = node(ROWS + """
      const said = (option, model) => { const row = at([option]).find((item) => item.id === option.id), sent = o.appChoice(row, model, "high").model;
        const state = o.startState({ row, model: sent, area: "Menu", routing: { steps: [{ step_id: "a" }] }, support: { data: { supported: true, step_id: "a", reason: "" } } });
        return [row.usable, state.ready, state.low || state.reason, state.who, state.retry]; };
      const all = {};
      for (const lang of ["en", "es"]) {
        i.setLanguage(lang);
        all[lang] = Object.fromEntries(Object.entries(OPTIONS).map(([name, option]) => [name, Object.fromEntries(option.models.map((model) => model.replace(/-high$/, "")).map((model) => [model, said(option, model)]))]));
      }
      console.log(JSON.stringify(all));
    """.replace("OPTIONS", json.dumps({"spent": option(7, 100), "low": option(7, 88), "own": option(7, 20, 95),
                                       "invented": option(7, 100, app="codex_cli", models=["alpha-1", "beta-1"], groups=("Alpha", "Beta team", "x"))})))
    fine = [True, True, "", False, False]
    for lang in ("en", "es"):
        found = out[lang]
        assert found["spent"]["gemini-4-argon"] == found["spent"]["gemini-3-flash"] == found["low"]["gemini-3-flash"] == fine
        assert found["own"]["gemini-3-flash"] == found["own"]["claude-opus-5-5"] == found["invented"]["alpha-1"] == fine
        for name, model, other in (("spent", "claude-opus-5-5", "gemini-4-argon, gemini-3-flash"), ("invented", "beta-1", "alpha-1")):
            usable, ready, reason, who, retry = found[name][model]
            assert (usable, ready, who, retry) == (True, False, True, True), name                      # the app stays; only that model stops
            assert reason.startswith(model + ": " + ("no usage left" if lang == "en" else "sin cuota")) and reason.endswith(other + "."), reason
    assert out["es"]["low"]["claude-opus-5-5"] == [True, True, "Antigravity tiene poca cuota: 88 % usado (queda 12 %). Se puede acabar a la mitad del trabajo. "
                                                   "Nada empieza hasta que toques «Empezar de todos modos».", False, False]
    # Case G: its own week has 5 % left and its group has room.
    assert out["en"]["own"]["gemini-4-argon"] == [True, False, "Antigravity has almost no quota: 95 % used (5 % left). Choose another option or wait until it renews.",
                                                  True, True]


@needs_node
def test_the_menu_of_the_office_turns_off_only_the_models_without_quota():
    out = node(ROWS + """
      i.setLanguage("en");
      const rows = at([OPTION]), row = rows.find((item) => item.id === "antigravity_cli"), who = o.whoOf(row);
      const paused = at([{ ...OPTION, available: false, selectable: false, reason: "quota_paused", pause: { until: null } }]).find((item) => item.id === "antigravity_cli");
      console.log(JSON.stringify({ models: o.appChoice(row, "gemini-3-flash").panel.models.map((item) => [item.value, item.spent || ""]), first: o.firstWho(rows, true), who, paused: [paused.usable, paused.why] }));
    """.replace("OPTION", json.dumps(option(7, 100))))
    assert [name for name, spent in out["models"] if spent] == ["claude-opus-5-5"]
    assert out["first"] == out["who"] == {"id": "antigravity_cli", "model": ""}
    assert out["paused"] == [False, "Paused by a usage limit · no end time available"]


CREATE = r"""
  const c = await import(__CREATE__);
  const state = (more) => ({ options: [OPTION], inUse: null, optionsFailed: false, choice: "antigravity_cli", models: {}, effort: "high", reviewerChoice: "", reviewerModel: "", answer: null, ...more });
"""


@needs_node
def test_creating_an_office_never_sends_a_model_without_quota_and_says_which_ones_have():
    out = node((CREATE + """
      i.setLanguage("en");
      const spent = state({ models: { antigravity_cli: "claude-opus-5-5" } }), free = state({ models: { antigravity_cli: "gemini-3-flash" } });
      const review = state({ choice: "model", reviewerChoice: "antigravity_cli", reviewerModel: "claude-opus-5-5" });
      const paused = { ...OPTION, available: false, selectable: false, reason: "quota_paused", pause: { until: null } };
      console.log(JSON.stringify({ spent: [c.chosen(spent), c.whoView(spent).hint, c.whoView(spent).model, c.whoView(spent).spent], free: [c.chosen(free), c.whoView(free).hint],
        review: [c.reviewerView(review).ready, c.reviewerView(review).choice, c.reviewerView(review).note], row: c.choiceRows([paused]).find((row) => row.id === "antigravity_cli").note }));
    """).replace("__CREATE__", json.dumps((STATIC_DIR / "extensions" / "offices" / "create-model.js").as_uri())).replace("OPTION", json.dumps(option(7, 100))))
    sent, hint, shown, marked = out["spent"]
    assert sent is None and shown == "claude-opus-5-5"                       # it stays chosen: the person changes it
    assert hint.startswith("claude-opus-5-5: no usage left") and hint.endswith("Choose one with usage left: gemini-4-argon, gemini-3-flash.")
    assert list(marked) == ["claude-opus-5-5"] and marked["claude-opus-5-5"].startswith("no usage left")
    assert out["free"][0]["model"].startswith("gemini-3-flash") and out["free"][1] == ""
    assert out["review"][:2] == [False, None] and out["review"][2] == hint
    assert out["row"] == "Paused by a usage limit · no end time available"
