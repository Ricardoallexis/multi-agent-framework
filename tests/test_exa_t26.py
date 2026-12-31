# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T26: Claude shows its models in every menu, and a new chat still starts with the one set in the app itself.

The names are the short ones Claude Code takes for the newest model of each family, so no new version of the framework is needed when
a model comes out. The catalog declares no closed list: nothing about how a task is assigned changes. No app is called."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from multiagent.executors.claude import MODEL_ALIASES, ClaudeAdapter
from multiagent.gui.composer_options_api import composer_executor_options
from tests.test_gui5_t49 import run_model
from tests.test_gui_executor_launch import EXECUTOR_IDS, GuiWorld, launch_body, post_launch
from tests.test_gui_executor_send_approves import needs_node, scene
from test_ofa_t17 import node
from test_ofa_t19 import CLAUDE, CODEX, kit

NAMES = ["opus", "sonnet", "haiku", "fable"]
OPTIONS = """
      const claudeOptions = (models = ["opus", "sonnet", "haiku", "fable"]) => ({ executor_id: "claude_cli", available: true, models, own_model: true, efforts: ["high", "low", "max", "medium", "xhigh"] });
      const claude = { id: "claude_cli", enabled: true, available: true };
"""


@pytest.fixture
def world(tmp_path, monkeypatch):
    instance = GuiWorld(tmp_path, monkeypatch)
    instance.configure(EXECUTOR_IDS)
    yield instance
    instance.client.close()
    instance.services.runs.close()


# --- the server ------------------------------------------------------------------------------------------------------

def _rows(world, **connected):
    rows = [{"id": executor_id, "enabled": True, "available": connected.get(executor_id, True)} for executor_id in EXECUTOR_IDS]
    return {item["executor_id"]: item for item in composer_executor_options(world.services.executors, connection_rows=rows)["executors"]}


def test_only_an_app_that_can_work_and_declares_no_list_gets_the_short_names(world):
    assert list(MODEL_ALIASES) == NAMES == list(ClaudeAdapter.suggested_models)
    rows = _rows(world)
    assert rows["claude_cli"]["models"] == NAMES and rows["claude_cli"]["own_model"] is True
    for executor_id in EXECUTOR_IDS:
        if executor_id != "claude_cli":
            assert not set(rows[executor_id].get("models") or []) & set(NAMES) and not rows[executor_id].get("own_model")
    off = _rows(world, claude_cli=False)["claude_cli"]
    assert not off["available"] and not off.get("models") and not off.get("own_model")


@pytest.mark.parametrize("names", [None, "opus", (), 7])
def test_an_adapter_with_no_names_or_strange_ones_gives_no_list(names):
    entry = {"executor_id": "one", "available": True, "models": []}
    executors = SimpleNamespace(registry=SimpleNamespace(resolve=lambda _id: SimpleNamespace(suggested_models=names)),
                                list_executors=lambda: [entry], composer_options=lambda: [entry])
    from multiagent.gui import composer_options_api
    assert composer_options_api._suggested_models(executors, "one") == []
    assert composer_options_api._suggested_models(None, "one") == [] and composer_options_api._suggested_models(executors, None) == []


@pytest.mark.parametrize("model, sent", [("opus", ["opus"]), ("fable", ["fable"]), (None, []), ("claude-opus-5-6", ["claude-opus-5-6"])])
def test_the_chosen_name_reaches_the_app_and_no_name_leaves_the_app_its_own(world, model, sent):
    response = post_launch(world, launch_body("claude_cli", model=model))
    assert response.status_code == 200, response.text
    argv = world.fake_cli.calls("claude")[0]["argv"]
    assert [argv[at + 1] for at, word in enumerate(argv) if word == "--model"] == sent


# --- the page --------------------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang, own, which", [("en", "App's default", "The one you set in the app"),
                                              ("es", "Modelo de la app", "El que tienes puesto en la app")])
def test_the_menu_starts_with_the_model_of_the_app_and_offers_the_four(lang, own, which):
    out = scene(OPTIONS + """
      api.connections = [claude, codex(5)];
      api.executors = [claudeOptions(), ...codexOptions()];
      const root = await mount(LANG, "simple");
      const chosen = () => byId(root, "ns-executor-trigger")?.textContent.trim() || "";
      await waitUntil(() => chosen().startsWith("Claude"), 5000, "Claude first");
      await pause(60);
      const start = [chosen(), byId(root, "ns-executor-trigger").getAttribute("title")];
      click(byId(root, "ns-executor-trigger"));
      const row = () => allElements(root).find((node) => node.getAttribute?.("data-executor") === "claude_cli");
      await waitUntil(() => row()?.getAttribute("aria-expanded") === "true", 5000, "the row, open");
      const radios = () => allElements(root).filter((node) => node.localName === "input" && node.getAttribute("data-kind") === "model");
      await waitUntil(() => radios().length === 5, 5000, "the models: " + radios().length);
      const shown = radios().map((node) => [node.getAttribute("data-value"), Boolean(node.checked), node.parentNode.textContent.trim()]);
      click(radios().find((node) => node.getAttribute("data-value") === "sonnet"));
      await waitUntil(() => chosen().includes("Sonnet"), 5000, "Sonnet in the box: " + chosen());
      await ready(root, "Fix the page title");
      submit(root);
      await waitUntil(() => launches().length === 1, 5000, "the launch");
      console.log(JSON.stringify({ start, shown, chosen: chosen(), model: launches()[0].body.model, effort: launches()[0].body.effort }));
      render(null, root);
    """.replace("LANG", json.dumps(lang)))
    assert out["start"] == ["Claude · Normal", f"Claude · {own} · Normal"]
    assert out["shown"] == [["", True, own + which], ["opus", False, "Opus"], ["sonnet", False, "Sonnet"], ["haiku", False, "Haiku"],
                            ["fable", False, "Fable"]]
    assert out["chosen"] == "Sonnet · Normal" and out["model"] == "sonnet" and out["effort"] == "medium"


@needs_node
def test_a_new_chat_sends_no_model_until_the_person_chooses_one():
    out = scene(OPTIONS + """
      api.connections = [claude];
      api.executors = [claudeOptions()];
      const root = await mount("en", "simple");
      await waitUntil(() => byId(root, "ns-executor-trigger")?.getAttribute("title") === "Claude · App's default · Normal", 5000, "its own model");
      const shown = byId(root, "ns-executor-trigger").textContent.trim();
      await ready(root, "Fix the page title");
      submit(root);
      await waitUntil(() => launches().length === 1, 5000, "the launch");
      console.log(JSON.stringify({ shown, model: launches()[0].body.model, effort: launches()[0].body.effort }));
      render(null, root);
    """)
    assert out == {"shown": "Claude · Normal", "model": None, "effort": "medium"}


@needs_node
def test_a_review_starts_with_the_model_of_the_app_and_takes_the_one_the_person_names():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const claude = { id: "claude_cli", label: "Claude", models: ["opus", "sonnet", "haiku", "fable"], ownModel: true, available: true };
      const codex = { id: "codex_cli", label: "Codex", models: ["gpt-6"], available: true };
      const byCodex = { executorId: "codex_cli", model: "gpt-6" };
      const ask = (text, author = byCodex) => { const r = m.reviewRequest(text, [codex, claude], author); return [r.ok, r.executorId ?? r.problem, r.model ?? null]; };
      console.log(JSON.stringify({
        choice: m.reviewChoices([codex, claude], byCodex), first: m.defaultReviewer([codex, claude], byCodex),
        plain: ask("que lo revise claude"), named: ask("que lo revise claude con opus"), english: ask("have Claude Sonnet review it"),
        unknown: ask("que lo revise claude con gpt-9"),
        itself: m.reviewChoices([claude], { executorId: "claude_cli", model: "opus" })[0].models,
      }));
    """)
    assert out["choice"] == [{"id": "claude_cli", "label": "Claude", "models": ["", *NAMES], "model": ""}]
    assert out["first"] == {"executorId": "claude_cli", "model": ""}
    assert out["plain"] == [True, "claude_cli", ""] and out["named"] == [True, "claude_cli", "opus"]
    assert out["english"] == [True, "claude_cli", "sonnet"] and out["unknown"][:2] == [False, "unknown_model"]
    assert out["itself"] == ["sonnet", "haiku", "fable"]


@needs_node
def test_the_choice_of_an_app_with_a_list_and_its_own_model():
    out = node("""
      i.setLanguage("en");
      const ctx = (model, extra = {}) => ({ executorId: "claude_cli", models: ["opus", "sonnet"], efforts: [], available: true, ownDefault: true,
        selected: { executorId: "claude_cli", model, effort: "" }, ...extra });
      console.log(JSON.stringify({
        own: [m.usableModel(ctx(""), ""), m.executorChoiceParts(ctx(""))], one: [m.usableModel(ctx("opus"), "opus"), m.pickExecutorChoice(ctx("opus"), "model", "")],
        gone: m.executorChoiceParts(ctx("old-model")), retired: m.executorChoiceParts(ctx("old-model", { modelRetired: ["old-model"] })), closed: m.usableModel(ctx("", { ownDefault: false }), ""),
        off: m.usableModel(ctx("", { available: false }), ""),
      }));
    """)
    assert out["own"] == [True, ["App's default"]] and out["one"] == [True, {"model": "", "effort": "", "level": "", "done": True}]
    assert out["retired"] == ["old-model"]      # MOD-T11: it stays chosen, never changed for the app's own
    assert out["gone"] == ["App's default"] and out["closed"] is False and out["off"] is False


@needs_node
def test_inside_an_office_the_models_of_claude_are_listed_after_its_own():
    out = kit("""
      await open();
      await waitUntil(() => rows().Claude?.off === false, 5000, "Claude can be chosen");
      await choose("Claude");
      if (!opened()) { click(chip()); await pause(); }
      const select = () => byId("ns-who-model");
      await waitUntil(() => Boolean(select()), 5000, "the list");
      console.log(JSON.stringify(allElements(select()).filter((item) => item.localName === "option").map((item) => [item.getAttribute("value") ?? item.value, words(item).trim()])));
    """, options=[CODEX, {**CLAUDE, "models": NAMES}])
    assert out == [["", "Modelo de la app"], ["opus", "Opus"], ["sonnet", "Sonnet"], ["haiku", "Haiku"], ["fable", "Fable"]]
