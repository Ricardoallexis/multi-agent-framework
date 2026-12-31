# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""MOD-T11: a chosen model that its app no longer has stays chosen, says so in one sentence and sends nothing until the
person chooses another one. One function (``goneModelText``) decides it for the chat, the offices, «Create an office» and the
projects. Nothing is ever changed by itself, what was written stays, and the sentence goes away if the model comes back.

The network and the clock are fakes; no real app runs."""
from __future__ import annotations

import json
import os
import re
import subprocess

import pytest

from edge_gate import EDGE, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_chat_switch import live_scene, switch_scene
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui_executor_send_approves import SERIALIZE
from tests.test_model_unverified_page import run_pure
from tests.test_ofa_t13 import OLLAMA_OFF, option, page as create_page
from tests.test_ofa_t19 import COPILOT as OFFICE_COPILOT, kit as office_kit
from tests.test_pry_t17 import NODE, STAGE_BOX, needs_node, page as project_page

pytestmark = needs_node

GONE = {"en": "kimi-k3 is no longer in Copilot. Choose another one.", "es": "kimi-k3 ya no está en Copilot. Elige otro."}
AGY_GONE = {"en": "gemini-3-pro is no longer in Antigravity. Choose another one.", "es": "gemini-3-pro ya no está en Antigravity. Elige otro."}
CODEX_GONE = {"en": "gpt-test is no longer in Codex. Choose another one.", "es": "gpt-test ya no está en Codex. Elige otro."}
COPILOT_ROW = option("copilot_cli", models=["gpt-big"], model_retired=["kimi-k3"], model_refused=[])
STAGED = [None, STAGE_BOX]


# --- the rule, in one place -----------------------------------------------------------------------------------------------

RULE = r"""
  const m = await import(__MODEL__);
  const { setLanguage } = await import(__I18N__);
  const { groupAgyModels } = await import(__PICKER__);
  const copilot = (model, extra = {}) => ({ executorId: "copilot_cli", models: ["gpt-big", "gpt-small"], efforts: ["low", "medium", "high"], wanted: "medium",
    modelStates: { "gpt-big": "checked", "gpt-small": "checked" }, modelRefused: ["gpt-bad"], modelRetired: ["kimi-k3"], available: true,
    selected: { executorId: "copilot_cli", model }, ...extra });
  const agy = (model, models, extra = {}) => ({ executorId: "antigravity_cli", models, variants: groupAgyModels(models), wanted: "high", available: true,
    selected: { executorId: "antigravity_cli", model }, ...extra });
"""


def test_a_retired_model_is_told_apart_from_a_listed_a_typed_and_a_missing_one_in_both_languages():
    out = run_pure(RULE + r"""
      const said = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        said[lang] = { gone: m.goneModelText(copilot("kimi-k3"), "kimi-k3"), listed: m.goneModelText(copilot("gpt-big"), "gpt-big"),
          typed: m.goneModelText(copilot("my-own"), "my-own"), none: m.goneModelText(copilot(""), ""),
          back: m.goneModelText(copilot("kimi-k3", { models: ["kimi-k3"], modelRetired: [] }), "kimi-k3"),
          still: m.goneModelText(copilot("kimi-k3", { models: ["kimi-k3"] }), "kimi-k3"),                       // the list wins
          older: m.goneModelText({ executorId: "copilot_cli", models: ["gpt-big"] }, "kimi-k3"),                // a server that does not say it
          refused: m.goneModelText(copilot("gpt-bad"), "gpt-bad"),
          agy: m.goneModelText(agy("gemini-3-pro-low", ["claude-opus-5-low"]), "gemini-3-pro-low"),
          level: m.goneModelText(agy("gemini-3-pro-low", ["gemini-3-pro-high"], { modelRetired: ["gemini-3-pro-low"] }), "gemini-3-pro-low"),
          unread: m.goneModelText(agy("gemini-3-pro-low", []), "gemini-3-pro-low") };
      }
      console.log(JSON.stringify(said));
    """)
    for lang in ("en", "es"):
        said = out[lang]
        assert said["gone"] == GONE[lang] and said["agy"] == AGY_GONE[lang]
        assert [said[key] for key in ("listed", "typed", "none", "back", "still", "older", "level", "unread")] == [""] * 8
    assert out["en"]["refused"] == "Copilot refused the model gpt-bad in this version."


def test_the_retired_model_stays_chosen_and_no_other_takes_its_place():
    out = run_pure(RULE + r"""
      setLanguage("en");
      const ctx = copilot("kimi-k3"), panel = m.executorPanel(ctx);
      const claude = { executorId: "claude_cli", models: ["opus"], efforts: [], wanted: "medium", ownDefault: true, available: true, modelRetired: ["old"],
        selected: { executorId: "claude_cli", model: "old" } };
      console.log(JSON.stringify({ settled: m.settleChoice(ctx), named: m.settleChoice(ctx, "kimi-k3"), pill: m.executorChoiceParts(ctx), gone: panel.gone, model: panel.model,
        rows: panel.models.map((item) => [item.value, item.checked, item.gone || ""]), levels: [panel.efforts, panel.note], usable: m.usableModel(ctx, "kimi-k3"),
        again: m.pickExecutorChoice(ctx, "model", "kimi-k3"), level: m.pickExecutorChoice(ctx, "effort", "low"),
        other: m.pickExecutorChoice(ctx, "model", "gpt-big"), typed: m.pickExecutorChoice(ctx, "model", "my-own"),
        own: [m.settleChoice(claude).model, m.executorPanel(claude).gone],
        elsewhere: m.executorPanel({ ...ctx, selected: { executorId: "codex_cli", model: "kimi-k3" } }).gone,        // the choice is of another app
        fine: [m.executorPanel(copilot("gpt-big")).gone, m.executorPanel(copilot("my-own")).gone, m.executorPanel(copilot("my-own")).models.at(-1)] }));
    """)
    assert out["settled"] == out["named"] == {"model": "kimi-k3", "effort": "", "base": "kimi-k3", "level": ""}
    assert out["pill"] == ["kimi-k3"] and out["model"] == "kimi-k3" and out["gone"] == GONE["en"]
    assert out["rows"] == [["gpt-big", False, ""], ["gpt-small", False, ""], ["kimi-k3", True, GONE["en"]]]
    assert out["levels"] == [[], ""] and out["usable"] is False and out["again"] is None and out["level"] is None
    assert out["other"]["model"] == "gpt-big" and out["typed"]["model"] == "my-own"           # a typed name is still allowed
    assert out["own"] == ["old", "old is no longer in Claude. Choose another one."]          # never the app's own model instead
    assert out["elsewhere"] == "" and out["fine"][:2] == ["", ""]
    assert out["fine"][2]["value"] == "my-own" and out["fine"][2]["unverified"] is True


def test_antigravity_keeps_a_model_with_none_of_its_levels_left_and_fits_one_that_lost_a_level():
    out = run_pure(RULE + r"""
      setLanguage("en");
      const none = agy("gemini-3-pro-high", ["claude-opus-5-low", "claude-opus-5-high"]), panel = m.executorPanel(none);
      const some = agy("gemini-3-pro-high", ["gemini-3-pro-low", "claude-opus-5-low"]), fits = m.executorPanel(some);
      const first = agy("", ["claude-opus-5-low", "claude-opus-5-high"], { selected: {} });
      console.log(JSON.stringify({ settled: m.settleChoice(none), named: m.settleChoice(none, "gemini-3-pro-high"), pill: m.executorChoiceParts(none), gone: panel.gone, model: panel.model,
        rows: panel.models.map((item) => [item.value, item.checked, item.gone || ""]), levels: [panel.efforts, panel.note], usable: m.usableModel(none, "gemini-3-pro-high"),
        level: m.pickExecutorChoice(none, "effort", "high"), other: m.pickExecutorChoice(none, "model", "claude-opus-5").model,
        some: { settled: m.settleChoice(some), named: m.settleChoice(some, "gemini-3-pro-high").model, usable: m.usableModel(some, "gemini-3-pro-high"), gone: fits.gone,
          rows: fits.models.map((item) => [item.value, item.checked]) },
        first: m.settleChoice(first).model }));
    """)
    assert out["settled"] == out["named"] == {"model": "gemini-3-pro-high", "effort": "", "base": "gemini-3-pro", "level": "high"}
    assert out["pill"] == ["gemini-3-pro", "High"] and out["gone"] == AGY_GONE["en"] and out["model"] == "gemini-3-pro"
    assert out["rows"] == [["claude-opus-5", False, ""], ["gemini-3-pro", True, AGY_GONE["en"]]]
    assert out["levels"] == [[], ""] and out["usable"] is False and out["level"] is None and out["other"] == "claude-opus-5-high"
    assert out["some"] == {"settled": {"model": "gemini-3-pro-low", "effort": "", "base": "gemini-3-pro", "level": "low"}, "named": "gemini-3-pro-low",
                           "usable": True, "gone": "", "rows": [["gemini-3-pro", True], ["claude-opus-5", False]]}
    assert out["first"] == "claude-opus-5-high"                          # with nothing chosen it still starts with the first one


def test_a_connection_joined_with_the_list_of_apps_knows_what_is_gone():
    out = run_pure(RULE + r"""
      setLanguage("en");
      const rows = { connections: [{ id: "copilot_cli" }, { id: "codex_cli" }, { id: "antigravity_cli" }, { id: "ollama" }] };
      const [copilotRow, codex, agyRow, ollama] = m.withAppQuota(rows, { executors: [
        { executor_id: "copilot_cli", models: ["gpt-big"], model_retired: ["kimi-k3"], model_refused: ["gpt-bad"] },
        { executor_id: "codex_cli", models: ["gpt-a"], model_retired: [], model_refused: [] },
        { executor_id: "antigravity_cli", models: ["gemini-3-pro-low"], model_retired: ["gemini-2-low"], model_refused: [] }] }).connections;
      console.log(JSON.stringify({ gone: m.goneForRow(copilotRow, "kimi-k3"), refused: m.goneForRow(copilotRow, "gpt-bad"), typed: m.goneForRow(copilotRow, "my-own"),
        listed: m.goneForRow(copilotRow, "gpt-big"), same: codex === rows.connections[1] && ollama === rows.connections[3], codex: m.goneForRow(codex, "gpt-z"),
        agy: [m.goneForRow(agyRow, "gemini-2-low"), m.goneForRow(agyRow, "gemini-3-pro-high")], none: [m.goneForRow(null, "x"), m.goneForRow(copilotRow, "")] }));
    """)
    assert out["gone"] == GONE["en"] and out["refused"] == "Copilot refused the model gpt-bad in this version."
    assert out["typed"] == out["listed"] == out["codex"] == "" and out["same"] is True and out["none"] == ["", ""]
    assert out["agy"] == ["gemini-2 is no longer in Antigravity. Choose another one.", ""]


def test_a_recipe_keeps_its_own_name_when_it_refused_the_model():
    out = run_pure(RULE + r"""
      setLanguage("en");
      const recipe = { executorId: "recipe_one", label: "One CLI", models: ["fast"], modelRefused: ["slow"] };
      console.log(JSON.stringify([m.goneModelText(recipe, "slow"), m.goneModelText({ ...recipe, label: "" }, "slow"), m.goneModelText(copilot("gpt-bad"), "gpt-bad")]));
    """)
    assert out == ["One CLI refused the model slow in this version.", "Another app refused the model slow in this version.",
                   "Copilot refused the model gpt-bad in this version."]


def test_an_office_and_a_project_never_change_a_chosen_name_that_is_in_no_list():
    out = run_pure(RULE + r"""
      const office = await import(new URL("./office-chat-model.js", __MODEL__));
      const who = await import(new URL("./who-prepares-model.js", __MODEL__));
      setLanguage("en");
      const row = (id, extra = {}) => ({ id, label: id, usable: true, models: ["gpt-a"], needsModel: id === "copilot_cli",
        option: { id, efforts: ["low", "medium"], model_states: { "gpt-a": "checked" }, model_refused: ["bad"], model_retired: ["old"], ...extra } });
      const chat = (item, model) => { const { model: used, spent, panel } = office.appChoice(item, model); return [used, spent, panel.models.at(-1).value]; };
      const part = (item, model) => { const { choice, why } = who.appPart(item, model, "medium"); return [choice && choice.model, why]; };
      const codex = row("codex_cli"), copilotRow = row("copilot_cli"), closed = row("codex_cli", { model_states: {} });
      console.log(JSON.stringify({ chat: [chat(codex, "my-own"), chat(copilotRow, "my-own")], part: [part(codex, "my-own"), part(copilotRow, "my-own")],
        listed: [chat(codex, "gpt-a")[0], part(codex, "gpt-a")[0], chat(codex, "")[0], part(codex, "")[0]], old: [chat(codex, "old"), part(codex, "old")],
        closed: chat(closed, "my-own")[0] }));
    """)
    assert out["chat"] == [["my-own", "", "my-own"], ["my-own", "", "my-own"]]
    assert out["part"] == [["my-own", ""], [None, ""]]                       # Copilot still asks for one of its list there
    assert out["listed"] == ["gpt-a", "gpt-a", "", ""]
    gone = "old is no longer in Codex. Choose another one."
    assert out["old"] == [["old", gone, "old"], [None, gone]]
    assert out["closed"] == ""                                               # an app that takes no typed name stays as it was


def test_every_screen_uses_the_one_rule_and_the_sentence_is_in_both_languages():
    js = STATIC_DIR / "js"
    model = (js / "new-session-model.js").read_text(encoding="utf-8")
    assert model.count('t("new_session.model_retired"') == 1 and model.count("export function goneModelText(") == 1
    for path in [*js.rglob("*.js"), *(STATIC_DIR / "extensions").rglob("*.js")]:
        if path.name != "new-session-model.js":
            assert "new_session.model_retired" not in path.read_text(encoding="utf-8"), path
    for lang, words in (("en", "{model} is no longer in {app}. Choose another one."), ("es", "{model} ya no está en {app}. Elige otro.")):
        texts = (STATIC_DIR / "i18n" / lang / "new-session.js").read_text(encoding="utf-8")
        assert re.findall(r'"new_session\.model_retired": "([^"]*)"', texts) == [words]


# --- a new chat -------------------------------------------------------------------------------------------------------------

CHAT = r"""
  const LANG = __LANG__;
  const row = (id) => ({ id, enabled: true, available: true });
  const app = (id, models, more = {}) => ({ executor_id: id, available: true, models, efforts: ["low", "medium", "high"],
    model_states: Object.fromEntries(models.map((name) => [name, "checked"])), model_refused: [], model_retired: [], ...more });
  const said = (root) => byClass(root, "ns-model-spent")?.textContent ?? null;
  const pillText = (root) => executorPill(root).textContent.trim();
  const sendOff = (root) => byClass(root, "ns-send").disabled;
  const wait = (test, label) => waitUntil(test, 5000, label);
  // Opening the menu reads the list of apps again, as in the page.
  const readAgain = async (root) => { if (menuOpen(root)) { click(executorPill(root)); await wait(() => !menuOpen(root), "the closed menu"); }
    const reads = () => calls.filter((call) => call.path === "/gui/api/composer/executors").length, before = reads();
    click(executorPill(root)); await wait(() => menuOpen(root) && reads() > before, "the list read again"); await pause(60); };
  const tryToSend = async (root) => { submit(root); enter(root); await pause(80); return { text: box(root).value, posts: launches().length }; };
"""


def chat_scene(steps: str, lang: str = "en", before: str = "") -> dict:
    return live_scene(before + CHAT.replace("__LANG__", json.dumps(lang)) + "\n{\n" + steps + "\n}\n")      # its own names, apart from the ones of the helpers


@pytest.mark.parametrize("lang", ["en", "es"])
def test_a_new_chat_keeps_the_retired_model_the_text_and_sends_nothing_until_another_is_chosen(lang):
    out = chat_scene(r"""
      api.connections = [row("copilot_cli")];
      api.executors = [app("copilot_cli", ["gpt-big", "kimi-k3"])];
      const root = await mount(LANG, "simple");
      await openExecutor(root, "copilot_cli", "kimi-k3");
      await ready(root, "Fix the page title");
      const before = { said: said(root), pill: pillText(root) };
      api.executors = [app("copilot_cli", ["gpt-big"], { model_retired: ["kimi-k3"] })];
      await readAgain(root);
      await wait(() => Boolean(said(root)), "the sentence");
      const radio = option(root, "model", "kimi-k3");
      const gone = { said: said(root), pill: pillText(root), off: sendOff(root), checked: radio.checked, disabled: radio.disabled, row: byClass(radio.parentNode, "ns-model-off").textContent,
        levels: Boolean(byClass(root, "ns-effort-col")), kept: await tryToSend(root) };
      click(option(root, "model", "gpt-big"));
      await wait(() => !sendOff(root), "it can be sent");
      const other = { said: said(root), pill: pillText(root), text: box(root).value };
      submit(root);
      await wait(() => launches().length === 1, "the launch");
      console.log(JSON.stringify({ before, gone, other, model: launches()[0].body.model, task: launches()[0].body.task, errors: consoleProblems }));
      render(null, root);
    """, lang)
    assert out["before"]["said"] is None and "kimi-k3" in out["before"]["pill"]
    gone = out["gone"]
    assert gone["said"] == gone["row"] == GONE[lang] and gone["pill"] == "kimi-k3" and gone["off"] is True
    assert gone["checked"] is True and gone["disabled"] is True and gone["levels"] is False
    assert gone["kept"] == {"text": "Fix the page title", "posts": 0}
    assert out["other"]["said"] is None and out["other"]["pill"].startswith("gpt-big") and out["other"]["text"] == "Fix the page title"
    assert out["model"] == "gpt-big" and out["task"] == "Fix the page title"


def test_the_sentence_goes_away_when_the_model_comes_back():
    out = chat_scene(r"""
      api.connections = [row("copilot_cli")];
      api.executors = [app("copilot_cli", ["gpt-big", "kimi-k3"])];
      const root = await mount(LANG, "simple");
      await openExecutor(root, "copilot_cli", "kimi-k3");
      await ready(root, "Fix the page title");
      api.executors = [app("copilot_cli", ["gpt-big"], { model_retired: ["kimi-k3"] })];
      await readAgain(root);
      await wait(() => Boolean(said(root)), "the sentence");
      api.executors = [app("copilot_cli", ["gpt-big", "kimi-k3"])];
      await readAgain(root);
      await wait(() => !said(root) && !sendOff(root), "the model again");
      const back = { pill: pillText(root), text: box(root).value };
      submit(root);
      await wait(() => launches().length === 1, "the launch");
      console.log(JSON.stringify({ back, model: launches()[0].body.model, effort: launches()[0].body.effort, errors: consoleProblems }));
      render(null, root);
    """)
    assert "kimi-k3" in out["back"]["pill"] and out["back"]["text"] == "Fix the page title"
    assert out["model"] == "kimi-k3" and out["effort"] == "medium"


@pytest.mark.parametrize("lang", ["en", "es"])
def test_antigravity_keeps_its_retired_model_and_uses_the_nearest_level_when_only_one_is_gone(lang):
    out = chat_scene(r"""
      api.connections = [row("antigravity_cli")];
      api.executors = [app("antigravity_cli", ["claude-opus-5-low", "gemini-3-pro-low", "gemini-3-pro-high"])];
      const root = await mount(LANG, "simple");
      await openExecutor(root, "antigravity_cli", "gemini-3-pro", "high");
      await ready(root, "Fix the page title");
      const before = pillText(root);
      api.executors = [app("antigravity_cli", ["claude-opus-5-low"], { model_retired: ["gemini-3-pro-high", "gemini-3-pro-low"] })];
      await readAgain(root);
      await wait(() => Boolean(said(root)), "the sentence");
      const gone = { said: said(root), pill: pillText(root), checked: option(root, "model", "gemini-3-pro").checked, other: option(root, "model", "claude-opus-5").checked, ...await tryToSend(root) };
      api.executors = [app("antigravity_cli", ["claude-opus-5-low", "gemini-3-pro-low"], { model_retired: ["gemini-3-pro-high"] })];
      await readAgain(root);
      await wait(() => !said(root) && !sendOff(root), "one level is left");
      submit(root);
      await wait(() => launches().length === 1, "the launch");
      console.log(JSON.stringify({ before, gone, model: launches()[0].body.model, errors: consoleProblems }));
      render(null, root);
    """, lang)
    high = {"en": "gemini-3-pro · High", "es": "gemini-3-pro · Alto"}[lang]
    assert out["before"] == high
    assert out["gone"] == {"said": AGY_GONE[lang], "pill": high, "checked": True, "other": False, "text": "Fix the page title", "posts": 0}
    assert out["model"] == "gemini-3-pro-low"


def test_a_name_the_person_typed_is_still_sent_and_a_retired_one_cannot_be_typed():
    out = chat_scene(r"""
      api.connections = [row("codex_cli")];
      api.executors = [app("codex_cli", ["gpt-a"], { model_retired: ["gpt-old"] })];
      const root = await mount(LANG, "simple");
      await openMenuOf(root);
      await wait(() => appRow(root, "codex_cli")?.getAttribute("aria-disabled") !== "true", "the apps");
      if (!byId(root, "ns-executor-other-model")) click(appRow(root, "codex_cli"));
      await wait(() => Boolean(byId(root, "ns-executor-other-model")), "the field");
      const use = () => byClass(root, "ns-executor-other-use");
      await put(root, "ns-executor-other-model", "gpt-old");
      const old = [use().disabled, byClass(root, "ns-picker-refused-model")?.textContent];
      await put(root, "ns-executor-other-model", "my-own-model");
      const own = [use().disabled, Boolean(byClass(root, "ns-picker-refused-model"))];
      click(use());
      await ready(root, "Fix the page title");
      const box2 = { said: said(root), pill: pillText(root) };
      submit(root);
      await wait(() => launches().length === 1, "the launch");
      console.log(JSON.stringify({ old, own, box2, model: launches()[0].body.model }));
      render(null, root);
    """)
    assert out["old"] == [True, "gpt-old is no longer in Codex. Choose another one."] and out["own"] == [False, False]
    assert out["box2"]["said"] is None and "my-own-model" in out["box2"]["pill"] and out["model"] == "my-own-model"


@pytest.mark.parametrize("after, words", [
    ('app("codex_cli", ["gpt-other"], { model_retired: ["gpt-test"] })', CODEX_GONE["en"]),
    ('app("codex_cli", ["gpt-other"], { model_refused: ["gpt-test"] })', "Codex refused the model gpt-test in this version."),
])
def test_an_app_that_refuses_the_model_shows_its_error_and_the_list_is_read_again(after, words):
    out = chat_scene(r"""
      const after = [__AFTER__];
      api.connections = [row("codex_cli")];
      api.executors = [app("codex_cli", ["gpt-test", "gpt-other"])];
      const root = await mount(LANG, "simple");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      api.routes["POST /gui/api/executors/launch"] = () => { api.executors = after; return reply({ detail: { code: "invalid_state", message: "Server refusal",
        details: { reason: "model_not_supported", executor_id: "codex_cli" } } }, 409); };
      const alerts = () => allElements(root).filter((node) => node.getAttribute?.("role") === "alert").length;
      submit(root);
      await wait(() => Boolean(said(root)), "the sentence");
      console.log(JSON.stringify({ said: said(root), pill: pillText(root), off: sendOff(root), alerts: alerts(), ...await tryToSend(root), errors: consoleProblems }));
      render(null, root);
    """.replace("__AFTER__", after))
    assert out == {"said": words, "pill": "gpt-test", "off": True, "alerts": 1, "text": "Fix the page title", "posts": 1}


# --- a chat that already started ----------------------------------------------------------------------------------------------

REFUSED = r"""
  twoApps();
  const refuse = (id, models, gone) => { api.routes["POST /gui/api/executors/launch"] = () => {
    api.executors = api.executors.map((item) => (item.executor_id === id ? app(id, models, { model_retired: [gone] }) : item));
    return reply({ detail: { code: "invalid_state", message: "Server refusal", details: { reason: "model_not_supported", executor_id: id } } }, 409); }; };
  const reads = () => calls.filter((call) => call.path === "/gui/api/composer/executors").length;
"""


def test_a_message_of_a_finished_chat_that_is_refused_for_its_model_reads_the_list_again():
    out = chat_scene(REFUSED + r"""
      const root = await open({ lang: "en", mode: "simple" });
      refuse("codex_cli", ["gpt-other"], "gpt-test");
      await write(root, "Finish the footer");
      const before = said(root);
      submit(root);
      await wait(() => Boolean(said(root)), "the sentence");
      const after = { said: said(root), text: box(root).value, posts: launches().length };
      console.log(JSON.stringify({ before, after, again: await tryToSend(root), errors: consoleProblems }));
      render(null, root);
    """)
    assert out["before"] is None
    assert out["after"] == {"said": CODEX_GONE["en"], "text": "Finish the footer", "posts": 1}
    assert out["again"] == {"text": "Finish the footer", "posts": 1}


def test_a_change_of_model_that_is_refused_keeps_the_card_with_its_text_and_reads_the_list_again():
    out = chat_scene(REFUSED + r"""
      onContext(() => reply(contextOf()), "codex_cli", "gpt-other");
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root, "codex_cli", "gpt-other");
      await put(root, "ns-switch-message", "Finish the footer");
      refuse("codex_cli", ["gpt-test"], "gpt-other");
      const before = reads();
      click(sendCard(root));
      await wait(() => problems(root).length > 0 && reads() > before, "the refusal");
      await pause(60);
      console.log(JSON.stringify({ message: message(root), problems: problems(root).length, reads: reads() - before, posts: launches().length, errors: consoleProblems }));
      render(null, root);
    """)
    assert out == {"message": "Finish the footer", "problems": 1, "reads": 1, "posts": 1}


@pytest.mark.parametrize("lang", ["en", "es"])
def test_a_finished_chat_says_it_keeps_the_text_and_goes_on_only_with_the_model_the_person_chooses(lang):
    out = chat_scene(r"""
      twoApps();
      api.executors = [app("codex_cli", ["gpt-other"], { model_retired: ["gpt-test"] })];
      onContext(() => reply(contextOf()), "codex_cli", "gpt-other");
      const root = await open({ lang: LANG, mode: "simple" });
      await write(root, "Finish the footer");
      await wait(() => Boolean(said(root)), "the sentence");
      const pill = pillText(root);
      const gone = { said: said(root), ...await tryToSend(root), writes: writes().length, card: Boolean(sw(root)) };      // «↑» stays for an answer about the result
      await openCard(root, "codex_cli", "gpt-other");
      const card = { message: message(root), problems: problems(root), posts: writes().length };
      click(sendCard(root));
      await wait(() => launches().length === 1, "the linked launch");
      console.log(JSON.stringify({ pill, gone, card, model: launches()[0].body.model, task: launches()[0].body.task, errors: consoleProblems }));
      render(null, root);
    """, lang)
    assert "gpt-test" in out["pill"]
    assert out["gone"] == {"said": CODEX_GONE[lang], "text": "Finish the footer", "posts": 0, "writes": 0, "card": False}
    assert out["card"] == {"message": "Finish the footer", "problems": [], "posts": 0}
    assert out["model"] == "gpt-other" and "Finish the footer" in out["task"]


STOPPED = r"""
  const ended = (state, outcome) => statusOf(Date.now() - 60000, { state, status: state,
    attempts: [{ attempt: 1, outcome, created_at: iso(Date.now() - 30000) }] },
    { turns: [{ by: "person", text: "Fix the page title", at: iso(Date.now() - 60000) }] });
"""


@pytest.mark.parametrize("lang", ["en", "es"])
def test_a_stopped_chat_leaves_the_card_with_the_sentence_and_the_text_and_sends_nothing(lang):
    out = chat_scene(STOPPED + r"""
      twoApps();
      api.executors = [app("codex_cli", ["gpt-other"], { model_retired: ["gpt-test"] })];
      onContext(() => reply(contextOf({ state: "paused", previous_chat_max: 24000 })), "codex_cli", "gpt-test");
      onContext(() => reply(contextOf({ state: "paused", previous_chat_max: 24000 })), "codex_cli", "gpt-other");
      api.routes["GET " + STATUS_PATH] = () => reply(ended("paused", "cancelled"));
      const root = await reopen("#new/exec/" + TASK_ID, { lang: LANG, mode: "simple" });
      await wait(() => Boolean(box(root)) && Boolean(byClass(root, "ns-track")), "the chat");
      await pause(150);
      await ready(root, "Now go on");
      submit(root);
      await wait(() => cardRead(root), "the card");
      await pause(150);
      const gone = { problems: problems(root), message: message(root), off: sendCard(root).disabled, posts: writes().length };
      click(sendCard(root)); await pause(80);
      gone.still = launches().length;
      await escape(root);
      const back = box(root).value;
      await openCard(root, "codex_cli", "gpt-other");
      const card = { message: message(root), problems: problems(root) };
      click(sendCard(root));
      await wait(() => launches().length === 1, "the launch");
      console.log(JSON.stringify({ gone, back, card, model: launches()[0].body.model, errors: consoleProblems }));
      render(null, root);
    """, lang)
    assert out["gone"] == {"problems": [CODEX_GONE[lang]], "message": "Now go on", "off": True, "posts": 0, "still": 0}
    assert out["back"] == "Now go on" and out["card"] == {"message": "Now go on", "problems": []}
    assert out["model"] == "gpt-other"


@pytest.mark.parametrize("lang", ["en", "es"])
def test_a_message_that_waits_in_a_reopened_chat_is_not_sent_with_a_retired_model(lang):
    out = chat_scene(STOPPED + r"""
      twoApps();
      api.executors = [app("codex_cli", ["gpt-other"], { model_retired: ["gpt-test"] })];
      onContext(() => reply(contextOf({ state: "needs_changes", previous_chat_max: 24000 })), "codex_cli", "gpt-other");
      const turn = (by, text, more = {}) => ({ by, text, at: iso(Date.now() - 50000), ...more });
      const waits = ended("needs_changes", "submitted");
      waits.turns = [...waits.turns, turn("app", "", { attempt: 1, outcome: "submitted", summary: "Done." }), turn("person", "Now go on")];
      api.routes["GET " + STATUS_PATH] = () => reply(waits);
      const root = await reopen("#new/exec/" + TASK_ID, { lang: LANG, mode: "simple" });
      await wait(() => Boolean(byClass(root, "ns-follow-resume")), "the message that waits");
      const again = () => { const part = byClass(root, "ns-follow-resume");
        return part && allElements(part).find((n) => n.localName === "button" && n.textContent.trim() === t("new_session.follow_up_new_session")); };
      const press = () => { if (again() && !again().disabled) click(again()); };      // as a browser: a disabled button takes no click
      press();                                                               // before the list of the app is read
      await pause(200);
      press(); await pause(80);
      const gone = { off: again()?.disabled, said: said(root), posts: launches().length, text: root.textContent.includes("Now go on") };
      console.log(JSON.stringify({ gone, errors: consoleProblems }));
      render(null, root);
    """, lang)
    assert out["gone"] == {"off": True, "said": CODEX_GONE[lang], "posts": 0, "text": True}


def test_a_chat_whose_model_the_app_refused_reads_the_list_once_and_waits_for_another_model():
    out = chat_scene(r"""
      const reads = () => calls.filter((call) => call.path === "/gui/api/composer/executors").length;
      const later = [app("codex_cli", ["gpt-other"], { model_retired: ["gpt-test"] })];
      api.routes["GET /gui/api/composer/executors"] = () => reply({ executors: launches().length ? later : api.executors });
      const { root, base } = await live({ status: { task: { task_id: "x", state: "failed", status: "failed", attempt: 1, sessions: [], routings: [{ created_at: iso(T0) }],
        attempts: [{ outcome: "failed", failure_kind: "other", created_at: iso(T0 + 60000) }], continuity: null }, latest_result: null } });
      onContext(() => reply(contextOf({ state: "failed", previous_chat_max: 24000 })), "codex_cli", "gpt-other", base);
      await wait(() => Boolean(said(root)), "the sentence");
      const read = reads();
      type(root, "Now go on"); await pause(60);
      const gone = { said: said(root), off: sendOff(root), ...await tryToSend(root), card: Boolean(sw(root)) };
      await pause(150);
      gone.reads = reads() - read;
      await openCard(root, "codex_cli", "gpt-other");
      const card = message(root);
      click(sendCard(root));
      await wait(() => launches().length === 2, "the second launch");
      console.log(JSON.stringify({ gone, card, model: launches()[1].body.model, errors: consoleProblems }));
      render(null, root);
    """)
    assert out["gone"] == {"said": CODEX_GONE["en"], "off": True, "text": "Now go on", "posts": 1, "card": False, "reads": 0}
    assert out["card"] == "Now go on" and out["model"] == "gpt-other"


# --- an office ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_job_of_an_office_does_not_start_with_a_retired_model_and_keeps_what_was_written(lang):
    out = office_kit(r"""
      await open(2, "#new/office/bakery", { lang: __LANG__ });
      const pick = (value) => { const select = byId("ns-who-model"); select.value = value; select.emit("change", { target: select, currentTarget: select }); return pause(); };
      const show = async () => { if (opened()) { click(chip()); await pause(); } click(chip()); await pause(); };      // the menu, open and read again
      await show();
      if (!byId("ns-who-model")) { click(optionsIn().find((item) => words(item).startsWith("Copilot"))); await waitUntil(() => whoName().startsWith("Copilot"), 5000, "Copilot"); await show(); }
      await pick("kimi-k3");
      click(area("Menú")); await send("Sopa y pan"); await ready(); await canStart();
      const before = whoName();
      W.options = [{ ...W.options[0], models: ["gpt-big"], model_retired: ["kimi-k3"] }];
      await show();
      await waitUntil(() => line().endsWith(__GONE__), 5000, "the sentence: " + line());
      const node = allElements(byId("ns-who-model")).find((item) => item.localName === "option" && words(item) === "kimi-k3");
      const gone = { name: whoName(), menu: words(allByClass("ns-auto-note", menu()).at(-1)), chosen: byId("ns-who-model").value, off: Boolean(node?.disabled), start: startButton().disabled,
        levels: Boolean(byId("ns-who-effort")) };
      click(startButton()); await pause(80); gone.sent = sent().length; gone.text = words(root).includes("Sopa y pan");
      await pick("gpt-big"); await canStart();
      const other = [whoName(), line()]; stay(); click(startButton());
      await waitUntil(() => posts("/gui/api/runs/run-1/app-step").length > 0, 5000, "the app");
      console.log(JSON.stringify({ before, gone, other, app: posts("/gui/api/runs/run-1/app-step")[0].body }));
    """.replace("__LANG__", json.dumps(lang)).replace("__GONE__", json.dumps(GONE[lang])),
                     options=[{**OFFICE_COPILOT, "models": ["gpt-big", "kimi-k3"], "model_retired": []}])
    assert "Copilot · kimi-k3" in out["before"] and "Copilot · kimi-k3" in out["gone"]["name"]
    assert out["gone"] == {**out["gone"], "menu": GONE[lang], "chosen": "kimi-k3", "off": True, "start": True, "levels": False, "sent": 0, "text": True}
    assert "gpt-big" in out["other"][0] and GONE[lang] not in out["other"][1]
    assert out["app"]["executor_id"] == "copilot_cli" and out["app"]["model"] == "gpt-big"


# --- «Create an office», a project and a stage ------------------------------------------------------------------------------------

@pytest.mark.parametrize("lang", ["en", "es"])
def test_creating_an_office_says_it_beside_the_button_and_waits_for_another_model(lang):
    out = create_page(r"""
      cfg.options = [cfg.options[0], { ...cfg.options[1], models: ["gpt-big", "kimi-k3"], model_retired: [] }];
      await start(); await choose("Copilot");
      const form = () => find(root, "offices-create-form")[0], select = () => allElements(form()).find((n) => n.localName === "select");
      const send = () => allElements(form()).find((n) => typeOf(n) === "submit"), wordsIn = () => allElements(form()).filter((n) => n.localName === "textarea").map((n) => n.value);
      const pick = async (value) => { select().value = value; select().emit("change"); await settle(); };
      await pick("kimi-k3");
      const before = [send().disabled, read(form()).includes(__GONE__)], written = wordsIn();
      cfg.options = [cfg.options[0], { ...cfg.options[1], models: ["gpt-big"], model_retired: ["kimi-k3"] }];
      render(null, root); await show();                                      // the screen opened again: it reads who is ready
      for (let i = 0; i < 60 && !read(form()).includes(__GONE__); i += 1) await settle();
      const item = () => allElements(select()).find((n) => n.localName === "option" && read(n) === "kimi-k3");
      const gone = { said: read(form()).split(__GONE__).length - 1, off: send().disabled, chosen: select().value, item: item()?.disabled, text: wordsIn(), levels: find(form(), "ns-effort").length };
      send().emit("click"); form().emit?.("submit"); await settle(); gone.calls = calls.length;
      await pick("gpt-big");
      console.log(JSON.stringify({ before, text: written, gone, after: [send().disabled, read(form()).includes(__GONE__)], left: item() === undefined }));
    """.replace("__GONE__", json.dumps(GONE[lang])), lang, [OLLAMA_OFF, option("copilot_cli")])
    assert out["before"] == [False, False]
    assert out["gone"] == {"said": 1, "off": True, "chosen": "kimi-k3", "item": True, "text": out["text"], "levels": 0, "calls": 0}
    assert any(out["text"]) and out["after"] == [False, False] and out["left"] is True


def test_the_app_that_reviews_a_new_office_says_it_too():
    out = create_page(r"""
      await start();
      const m = await import(__CREATE_MODEL__);
      const view = (reviewerModel) => m.reviewerView({ answer: { executor_id: "claude_cli" }, options: cfg.options, inUse: null, reviewerChoice: "copilot_cli", reviewerModel, effort: "medium" });
      const gone = view("kimi-k3"), fine = view("gpt-big"), typed = view("never-seen");
      console.log(JSON.stringify({ gone: [gone.note, gone.ready, gone.model, gone.effort, gone.models], fine: [fine.ready, fine.model], typed: [typed.ready, typed.model] }));
    """, "en", [OLLAMA_OFF, option("claude_cli", models=["opus"]), COPILOT_ROW])
    assert out["gone"] == [GONE["en"], False, "kimi-k3", None, ["gpt-big", "kimi-k3"]]
    assert out["fine"] == [True, "gpt-big"] and out["typed"] == [False, ""]          # an app that takes no typed name asks for one, as before


@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("stage", STAGED, ids=["project", "stage"])
def test_preparing_a_project_or_a_stage_says_it_and_waits_for_another_model(lang, stage):
    out = project_page(r"""
      const selects = () => allElements(root).filter((n) => n.localName === "select"), pick = async (value) => { selects()[0].value = value; selects()[0].emit("change"); await settle(); };
      const send = () => allElements(find(root, "project-new-form")[0]).filter((n) => n.localName === "button" && hasClass(n, "btn")).at(-1);
      write("project-new-text", "Plan a launch"); await settle();
      await choose("Copilot"); await pick("kimi-k3");
      const before = [send().disabled, read(root).includes(__GONE__)];
      cfg.options = [cfg.options[0], { ...cfg.options[1], models: ["gpt-big"], model_retired: ["kimi-k3"] }];
      render(null, root); await draw(); write("project-new-text", "Plan a launch");      // the box opened again: its text was already lost on closing, before this
      for (let i = 0; i < 60 && !read(root).includes(__GONE__); i += 1) await settle();
      const item = () => allElements(selects()[0]).find((n) => n.localName === "option" && read(n) === "kimi-k3");
      const gone = { said: read(root).split(__GONE__).length - 1, off: send().disabled, chosen: selects()[0].value, item: item()?.disabled, text: box("project-new-text").value };
      send().emit("click"); await settle(); gone.calls = calls.length;
      await pick("gpt-big");
      console.log(JSON.stringify({ before, gone, after: [send().disabled, read(root).includes(__GONE__)] }));
    """.replace("__GONE__", json.dumps(GONE[lang])), OLLAMA_OFF, option("copilot_cli", models=["gpt-big", "kimi-k3"], model_retired=[]), language=lang, stage=stage)
    assert out["before"] == [False, False]
    assert out["gone"] == {"said": 1, "off": True, "chosen": "kimi-k3", "item": True, "text": "Plan a launch", "calls": 0}
    assert out["after"] == [False, False]


# --- the sentence at 390 px (MAF_EDGE=1) --------------------------------------------------------------------------------------------

MEASURE = r"""(() => {
  const shown = [...document.querySelectorAll(".ns-model-spent, .ns-model-off")].filter((el) => el.getClientRects().length > 0);
  return { texts: shown.map((el) => el.textContent), pageScroll: document.documentElement.scrollWidth - innerWidth,
    inside: shown.every((el) => { const box = el.getBoundingClientRect(); return box.left >= -0.5 && box.right <= innerWidth + 0.5 && el.scrollWidth <= el.clientWidth + 1; }) };
})()"""


@needs_edge
def test_the_sentence_fits_at_390_px_in_both_languages_in_edge(tmp_path):
    name = "claude-opus-5-5-preview-with-a-very-long-name-2026-12"
    pages = {lang: chat_scene(SERIALIZE + r"""
      api.connections = [row("copilot_cli")];
      api.executors = [app("copilot_cli", ["gpt-big", __NAME__])];
      const root = await mount(LANG, "simple");
      await openExecutor(root, "copilot_cli", __NAME__);
      await ready(root, "Fix the page title");
      api.executors = [app("copilot_cli", ["gpt-big"], { model_retired: [__NAME__] })];
      await readAgain(root);
      await wait(() => Boolean(said(root)), "the sentence");
      console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
      render(null, root);
    """.replace("__NAME__", json.dumps(name)), lang)["html"] for lang in ("en", "es")}
    page = tmp_path / "page.json"
    page.write_text(json.dumps(pages), encoding="utf-8")
    styles = tmp_path / "app-and-panels.css"
    styles.write_text((STATIC_DIR / "app.css").read_text(encoding="utf-8") + "\n" + (STATIC_DIR / "panels.css").read_text(encoding="utf-8"), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(page))}, "utf8"));
      for (const [width, height] of [[390, 844], [1280, 800]]) for (const lang of ["en", "es"]) {{
        await resize(width, height);
        await load(`<main class="content">${{pages[lang]}}</main>`, ".ns-model-spent");
        cases.push({{ width, lang, ...(await evaluate({json.dumps(MEASURE)})) }});
      }}
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(styles), str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
                            capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    cases = json.loads(result.stdout)
    assert len(cases) == 4
    for case in cases:
        assert case["texts"] == [GONE[case["lang"]].replace("kimi-k3", name)] * 2 and case["inside"] is True and case["pageScroll"] <= 0, case


def test_a_card_opened_for_a_model_that_is_there_stays_as_it_was():
    out = switch_scene(r"""
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      console.log(JSON.stringify({ problems: problems(root), title: byClass(root, "ns-switch-title").textContent, off: sendCard(root).disabled, errors: consoleProblems }));
      render(null, root);
    """)
    assert out["problems"] == [] and out["title"] == "Continue with Copilot"
