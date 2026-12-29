# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""A second app may suggest changes to an office draft without replacing it."""
from __future__ import annotations

import json

import pytest

from launch_click_helpers import approve_click, click_request
from multiagent.services.office_draft import REVIEW_OBJECTIVE, parse_app_review
from tests.test_ofa_t12 import world  # noqa: F401
from tests.test_ofa_t11 import MODEL, needs_node, run_node
from tests.test_ofa_t13 import CLAUDE, CODEX, COPILOT, OLLAMA_OFF, option
from tests.test_ofa_t18 import NARROW, page


DRAFT = {"name": "Bakery", "description": "Plans a bakery.", "areas": [
    {"name": "Menu", "purpose": "Plans the menu", "asks": "What should be sold?",
     "delivers": "A menu", "rules": ["Check prices."], "sensitive": False}]}
BODY = {"text": "Plan my bakery", "draft": DRAFT, "executor_id": "claude_cli"}
DRAFT_URL = "/gui/api/offices/draft"
URL = DRAFT_URL + "/review"


def post(world, body):
    return world.client.post(URL, headers=world.headers, json=body)


def approved(world, body):
    challenge = post(world, body)
    details = click_request(challenge)
    assert details is not None, challenge.text
    return post(world, {**body, "approval_id": approve_click(world.services, details)})


def test_review_needs_its_own_click_and_keeps_the_draft(world, monkeypatch):
    monkeypatch.setattr(world.services.envelopes, "get_result", lambda _task: {
        "summary": "Review", "decisions": [], "risks": ["A1 | Clarify prices.", "oficina | Add a delivery policy."]})
    before = json.dumps(DRAFT, sort_keys=True)
    assert click_request(post(world, BODY)) is not None
    assert not world.captured["runs"]
    response = approved(world, BODY)
    assert response.status_code == 200, response.text
    assert response.json()["suggestions"] == ["Menu: Clarify prices.", "Add a delivery policy."]
    assert json.dumps(DRAFT, sort_keys=True) == before
    assert len(world.captured["runs"]) == 1
    assert "Plan my bakery" in world.captured["blobs"][0]
    assert "Check prices." in world.captured["blobs"][0]


def test_bad_review_is_invalid_output_and_empty_review_is_valid(world, monkeypatch):
    result = {"summary": "Review", "decisions": [], "risks": ["unexpected text"]}
    monkeypatch.setattr(world.services.envelopes, "get_result", lambda _task: result)
    assert approved(world, BODY).json()["reason"] == "invalid_output"
    result["risks"] = []
    assert approved(world, BODY).json()["suggestions"] == []
    del result["risks"]                                        # optional in a task result: an app with nothing to say omits it
    assert approved(world, BODY).json()["suggestions"] == []


def test_the_name_of_an_area_is_not_repeated():
    result = {"risks": ["A1 | Menu: List the prices.", "A1 | menu should list prices.", "A1 | Menus need prices.",
                        "oficina | Menu goes first."]}
    assert parse_app_review(result, ["Menu"]) == ["Menu: List the prices.", "menu should list prices.",
                                                  "Menu: Menus need prices.", "Menu goes first."]


@pytest.mark.parametrize("result,suggestions", [
    ({}, []),
    ({"verdict": "ready", "risks": []}, []),
    ({"risks": ["A1 | Make it shorter.", "A2 | Make it shorter.", "oficina | Make it shorter."]},
     ["Menu: Make it shorter.", "Orders: Make it shorter.", "Make it shorter."]),
    ({"risks": ["Oficina | One.", "OFFICE | Two.", "a2 | Three."]}, ["One.", "Two.", "Orders: Three."]),
    ({"risks": ["oficina | Print the menu on A2 paper."]}, ["Print the menu on A2 paper."]),
    ({"decisions": ["Reviewed the draft."], "risks": ["A1 | Add prices."]}, ["Menu: Add prices."]),
    ({"verdict": "blocked", "risks": ["A1 | Add prices."]}, ["Menu: Add prices."]),
])
def test_a_review_says_which_area_each_suggestion_is_for(result, suggestions):
    assert parse_app_review({"summary": "Review", "decisions": [], **result}, ["Menu", "Orders"]) == suggestions


@pytest.mark.parametrize("result", [
    {"decisions": ["A1 | Add prices."]}, {"decisions": ["A1 | Add prices."], "risks": []},
    {"verdict": "blocked"}, {"verdict": "blocked", "risks": []}, {"verdict": "failed", "risks": []}, {"verdict": "needs_changes", "risks": []},
    {"risks": ["A3 | No such area."]}, {"risks": ["A0 | No such area."]}, {"risks": ["Menu | Not a marker."]}, {"risks": ["A1 | One.", "Add prices."]},
    {"risks": ["A1 | One more."] * 7},
])
def test_a_review_that_was_not_done_is_never_told_as_no_changes(result):
    with pytest.raises(ValueError):
        parse_app_review({"summary": "Review", "decisions": [], **result}, ["Menu", "Orders"])


def test_the_app_is_told_how_to_name_the_areas_and_to_say_nothing():
    for words in ("Use risks [] when you suggest nothing.", "Copy the markers exactly as shown.",
                  "Use the marker only before the bar; inside a suggestion call each area by its name."):
        assert words in REVIEW_OBJECTIVE


def test_a_click_for_a_correction_never_starts_a_review_nor_the_other_way(world):
    fix = {"text": BODY["text"], "executor_id": BODY["executor_id"], "previous": DRAFT, "correction": "review"}
    send = {DRAFT_URL: fix, URL: BODY}
    for asked, used in ((DRAFT_URL, URL), (URL, DRAFT_URL)):
        details = click_request(world.client.post(asked, headers=world.headers, json=send[asked]))
        click = approve_click(world.services, details)
        crossed = world.client.post(used, headers=world.headers, json={**send[used], "approval_id": click})
        assert crossed.status_code == 409 and not world.captured["runs"], crossed.text


@needs_node
def test_suggestion_is_a_turn_and_apply_only_fills_the_correction():
    out = run_node(MODEL + r"""
      await office.loadOptions(async () => ({ options: [
        { id: "claude_cli", kind: "app", selectable: true, models: [] },
        { id: "codex_cli", kind: "app", selectable: true, models: [] }
      ] }));
      office.choose("claude_cli"); office.setText("Plan my bakery");
      office.ask(send); sent.at(-1).resolve({ reason: "", draft: __DRAFT__, executor_id: "claude_cli" }); await tick();
      const before = JSON.stringify(office.state.answer.draft);
      office.chooseReviewer("codex_cli");
      const quiet = sent.length;
      office.review(send); office.review(send);
      const body = sent.at(-1).body;
      sent.at(-1).resolve({ reason: "", suggestions: ["Clarify prices."], executor_id: "codex_cli" }); await tick();
      const turn = m.turnView(office.state.turns.at(-1));
      office.applySuggestion(office.state.turns.length - 1, 0);
      console.log(JSON.stringify({ quiet, count: sent.length, body, before, after: JSON.stringify(office.state.answer.draft),
        turn, correction: office.state.correction }));
    """, DRAFT=DRAFT)
    assert out["quiet"] == 1 and out["count"] == 2
    assert out["body"]["draft"] == DRAFT and out["body"]["executor_id"] == "codex_cli"
    assert out["before"] == out["after"]
    assert out["turn"]["author"] == "Codex" and out["turn"]["suggestions"] == ["Clarify prices."]
    assert out["correction"] == "Clarify prices."


@needs_node
def test_the_model_of_the_opinion_does_not_change_who_corrects():
    out = run_node(MODEL + r"""
      await office.loadOptions(async () => ({ options: __OPTIONS__ }));
      office.choose("claude_cli"); office.setText("Plan my bakery");
      office.ask(send); sent.at(-1).resolve({ reason: "", draft: __DRAFT__, executor_id: "claude_cli" }); await tick();
      office.choose("codex_cli"); office.chooseModel("gpt-a");
      office.chooseReviewer("codex_cli"); office.chooseReviewerModel("gpt-b");
      const who = m.chosen(office.state).model; office.review(send); const asked = sent.at(-1).body.model;
      sent.at(-1).resolve({ reason: "", suggestions: [] }); await tick();
      office.chooseReviewer("codex_cli"); const same = m.reviewerView(office.state).model;
      office.chooseReviewer("copilot_cli"); const other = m.reviewerView(office.state).model;
      console.log(JSON.stringify({ who, asked, same, other }));
    """, DRAFT=DRAFT, OPTIONS=[CLAUDE, option("codex_cli", models=["gpt-a", "gpt-b"]), COPILOT])     # Copilot has a gpt-b too
    assert out == {"who": "gpt-a", "asked": "gpt-b", "same": "gpt-b", "other": ""}


@needs_node
def test_a_draft_too_big_for_an_opinion_says_what_fits():
    out = run_node(MODEL + r"""
      const read = (language) => { ui.setLanguage(language); return m.noticeView({ reason: "draft_too_long", executor_id: "codex_cli" }, true).text; };
      console.log(JSON.stringify([read("en"), read("es")]));
    """, DRAFT=DRAFT)
    assert "6 areas" in out[0] and "16 rules" in out[0] and "6 áreas" in out[1] and "16 reglas" in out[1]


# --- the page ------------------------------------------------------------------------------------------------------------

REVIEW = r"""
  const { officeDraft } = await import(__CREATE__);
  const block = () => find(root, "offices-create-review")[0];
  const pick = async (id, value) => { const select = box(id); select.value = value; select.emit("change"); await settle(); };
  const opinion = async (suggestions) => { await pick("offices-create-reviewer", "codex_cli"); press(text("create.review.ask")); await settle(); if (suggestions) await answer({ reason: "", suggestions }); };
  const applies = () => find(root, "offices-create-suggestions").flatMap((n) => allElements(n).filter((b) => b.localName === "button" && hasClass(b, "btn")));
  const apply = async (index) => { applies()[index].focus(); applies()[index].emit("click"); await settle(); return box("offices-create-correction").value; };
"""


@needs_node
@pytest.mark.parametrize("language,labels", [("en", ["Apply: Menu: Clarify prices.", "Apply: Add a delivery policy."]),
                                             ("es", ["Aplicar: Menu: Clarify prices.", "Aplicar: Add a delivery policy."])])
def test_apply_adds_to_what_is_written_and_takes_the_person_to_the_box(language, labels):
    out = page(REVIEW + r"""
      await drafted18(); write("offices-create-correction", "Add wedding cakes"); await settle();
      await opinion(["Menu: Clarify prices.", "Add a delivery policy."]);
      const total = calls.length, one = await apply(0), focus = document.activeElement === box("offices-create-correction");
      const two = await apply(1), again = await apply(0);
      write("offices-create-correction", ""); await settle();
      console.log(JSON.stringify({ one, focus, two, again, alone: await apply(1), sent: calls.length - total, labels: applies().map((b) => b.getAttribute("aria-label")), off: applies().map((b) => Boolean(b.disabled)) }));
    """, language)
    assert out["one"] == "Add wedding cakes\nMenu: Clarify prices." and out["focus"] is True
    assert out["two"] == out["again"] == out["one"] + "\nAdd a delivery policy." and out["alone"] == "Add a delivery policy."
    assert out["labels"] == labels and out["off"] == [False, False] and out["sent"] == 0


@needs_node
def test_apply_is_off_while_it_cannot_work():
    out = page(REVIEW + r"""
      await drafted18(); await opinion(["Clarify prices."]);
      officeDraft.startEdit(0); await settle(); const editing = applies()[0].disabled;
      officeDraft.cancelEdit(); await settle(); await opinion(null); const waits = applies()[0].disabled;
      await answer({ reason: "", suggestions: [] });
      console.log(JSON.stringify([editing, waits, Boolean(applies()[0].disabled)]));
    """)
    assert out == [True, True, False]


@needs_node
@pytest.mark.parametrize("step", ["opinion", "edit"])
def test_going_forward_after_an_opinion_or_an_edit_leaves_no_false_note(step):
    out = page(REVIEW + r"""
      await drafted18();
      await correct18("Two", reply({ name: "Two" }, { changes: none, missing_areas: ["News"] }));
      await correct18("Three", reply({ name: "Three" }, { changes: none }));
      const look = () => ({ name: read(find(root, "offices-create-draft")[0]).includes("Two") ? "Two" : "Three", notes: officeDraft.state.turns.filter((turn) => turn.kind === "back").length,
        lost: find(root, "offices-create-lost").length, inTurn: turns().filter((n) => find(n, "offices-create-lost").length).length });
      press(text("create.previous")); await settle(); const back = look();
      if (cfg.step === "opinion") await opinion(["Clarify prices."]);
      else { officeDraft.startEdit(0); officeDraft.setEdit("name", "Card"); officeDraft.saveEdit(); await settle(); }
      const then = look(); press(text("create.newer")); await settle();
      console.log(JSON.stringify({ back, then, forward: look() }));
    """, step=step)
    assert out["back"] == out["then"] == {"name": "Two", "notes": 1, "lost": 1, "inTurn": 0}
    assert out["forward"] == {"name": "Three", "notes": 0, "lost": 0, "inTurn": 0}


@needs_node
def test_on_a_narrow_screen_an_opinion_that_arrived_meanwhile_opens_the_conversation():
    out = page(REVIEW + r"""
      const shown = () => ["offices-create-talk", "offices-create-draft"].map((cls) => !find(root, cls)[0].hidden);
      await drafted18(); allElements(root).filter((n) => n.getAttribute("role") === "tab")[0].emit("click"); await settle();
      await opinion(null); render(null, root); await answer({ reason: "", suggestions: ["Clarify prices."] });
      await show(); const arrived = shown();
      render(null, root); officeDraft.startEdit(0); officeDraft.setEdit("name", "Card"); officeDraft.saveEdit();
      await show(); console.log(JSON.stringify({ arrived, edited: shown() }));
    """, before=NARROW)
    assert out == {"arrived": [True, False], "edited": [False, True]}


@needs_node
@pytest.mark.parametrize("language,fix", [("en", "Get the others ready in Apps and models"), ("es", "Dejar listas las demás en Apps y modelos")])
def test_without_another_ready_app_there_is_a_link_to_apps_and_models(language, fix):
    out = page(REVIEW + r"""
      await drafted18();
      const links = allElements(block()).filter((n) => n.localName === "a").map((n) => [n.getAttribute("href"), read(n)]);
      console.log(JSON.stringify({ links, choose: read(block()).split(text("create.review.choose")).length - 1, off: button(text("create.review.ask")).disabled }));
    """, language, options=(OLLAMA_OFF, CLAUDE, option("codex_cli", False, reason="disabled", missing_step="enable")))
    assert out == {"links": [["#apps", fix]], "choose": 1, "off": True}            # only the first line of the list says «choose»


@needs_node
def test_an_app_that_needs_a_model_says_so():
    out = page(REVIEW + r"""
      await drafted18(); await pick("offices-create-reviewer", "copilot_cli");
      const look = () => [read(block()).includes(text("create.who.model_needed", { app: "Copilot" })), button(text("create.review.ask")).disabled, allElements(block()).filter((n) => n.localName === "a").length];
      const without = look(); await pick("offices-create-review-model", "gpt-c");
      console.log(JSON.stringify([without, look()]));
    """, options=(OLLAMA_OFF, CLAUDE, COPILOT))
    assert out == [[True, True, 0], [False, False, 0]]


@needs_node
def test_the_list_goes_back_to_its_first_line_when_the_reviewer_becomes_the_author():
    out = page(REVIEW + r"""
      await drafted18(); await opinion([]); const before = box("offices-create-reviewer").value;
      await choose("Codex"); await correct18("Shorter", reply({}, { executor_id: "codex_cli", changes: none }));
      console.log(JSON.stringify([before, box("offices-create-reviewer").value, button(text("create.review.ask")).disabled]));
    """)
    assert out == ["codex_cli", "", True]
