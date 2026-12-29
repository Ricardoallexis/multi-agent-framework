# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T21c, the page: an activated CLI recipe in «New chat».

``GET /gui/api/composer/executors`` names the recipe and lists only a recipe that is on. In advanced mode the app menu of
the chat adds the recipes at its end (``recipeChoices``); simple mode does not show them. The chat and a reopened chat
carry the recipe's name (never «unknown app»), and a chat without usage figures shows only its time. The network and the
clock are fakes here; no program runs and no real app is started."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from test_executor_recipe_launch import NAME, RID, activate, never_a_real_cli, world  # noqa: F401  (fixtures are used by name)
from tests.test_gui_executor_reopen import TASK_ID, scene
from tests.test_gui_project_folders import run_folder_scene

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
COMPOSER = "/gui/api/composer/executors"


def run_model(body: str) -> dict:
    script = body.replace("__MODEL__", json.dumps((JS / "new-session-model.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# --------------------------------------------------------------------------- criterion 3: the server's list

def test_the_composer_list_names_an_activated_recipe_with_its_models_and_levels(world):
    def rows():
        found = world.client.get(COMPOSER, headers=world.auth)
        assert found.status_code == 200
        return [row for row in found.json()["executors"] if row["executor_id"] == RID]

    assert rows() == []                                              # never activated: not offered
    activate(world.services, RID)
    (row,) = rows()
    assert row["label"] == NAME and row["surface"] == "recipe_cli" and row["mode"] == "manual"
    assert row["available"] is True and row["models"] == ["fake-model-1"] and row["efforts"] == ["high", "low"]
    assert set(row["effort_states"]) == {"high", "low"}
    assert all(state in {"checked", "unverified"} for state in row["effort_states"].values())
    world.services.executor_activations.pause_agent(RID, [{"field": "recipe", "from": "a", "to": "b"}])
    assert rows() == []                                              # paused: not offered
    other = [row for row in world.client.get(COMPOSER, headers=world.auth).json()["executors"] if row["executor_id"] != RID]
    assert all("label" not in row or row["surface"] == "recipe_cli" for row in other)     # the houses' rows keep their shape


def test_a_recipe_that_was_removed_is_not_offered(world):
    activate(world.services, RID)
    world.services.cli_recipes.remove(RID, actor="user:gui")
    ids = [row["executor_id"] for row in world.client.get(COMPOSER, headers=world.auth).json()["executors"]]
    assert RID not in ids


# --------------------------------------------------------------------------- criterion 7: the pure rows

@needs_node
def test_recipe_choices_keeps_only_available_recipe_rows_and_never_invents_a_name():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const row = (id, surface, extra = {}) => ({ executor_id: id, surface, available: true, models: ["a"], efforts: [], ...extra });
      const rows = [row("claude_cli", "claude_cli"), row("recipe_one", "recipe_cli", { label: "One CLI" }),
        row("recipe_off", "recipe_cli", { label: "Off", available: false }), row("recipe_bare", "recipe_cli"),
        row("recipe_blank", "recipe_cli", { label: "   " }), row("recipe_text", "recipe_cli", { label: 42 }),
        { surface: "recipe_cli", available: true }, null, "text"];
      console.log(JSON.stringify({
        array: m.recipeChoices(rows), state: m.recipeChoices({ options: rows }), none: m.recipeChoices(null),
        undef: m.recipeChoices(undefined), text: m.recipeChoices("recipe_one"), empty: m.recipeChoices({ options: [] }),
        notAList: m.recipeChoices({ options: "x" }),
      }));
    """)
    expected = [{"id": "recipe_one", "label": "One CLI", "kind": "executor", "selectable": True},
                {"id": "recipe_bare", "label": "recipe_bare", "kind": "executor", "selectable": True},
                {"id": "recipe_blank", "label": "recipe_blank", "kind": "executor", "selectable": True},
                {"id": "recipe_text", "label": "recipe_text", "kind": "executor", "selectable": True}]
    assert out["array"] == expected and out["state"] == expected
    for key in ("none", "undef", "text", "empty", "notAList"):
        assert out[key] == [], key


@needs_node
def test_a_chat_without_usage_figures_shows_only_its_time():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const T0 = Date.parse("2026-12-10T20:00:00.000000+00:00");
      const iso = (seconds) => new Date(T0 + seconds * 1000).toISOString().replace("Z", "000+00:00");
      const done = (attempt) => ({ task_id: "gui-executor-x", state: "submitted", status: "submitted", sessions: [],
        routings: [{ created_at: iso(2) }], continuity: null, attempts: [attempt] });
      const line = (task, usage = null) => m.executorTrackLine({ task, clickedAt: T0, now: T0 + 999999, usage });
      console.log(JSON.stringify({
        none: line(done({ outcome: "submitted", created_at: iso(252) })),
        empty: line(done({ outcome: "submitted", created_at: iso(252), usage: {} })),
        zeros: line(done({ outcome: "submitted", created_at: iso(252), usage: { input_tokens: 0, output_tokens: 0 } }), { total_tokens: 0 }),
        some: line(done({ outcome: "submitted", created_at: iso(252), usage: { input_tokens: 7, output_tokens: 3 } })),
      }));
    """)
    assert out["none"]["text"] == "Done · 4 min 10 s" and out["empty"]["text"] == "Done · 4 min 10 s"
    assert out["zeros"]["text"] == "Done · 4 min 10 s"
    assert out["some"]["text"] == "Done · 4 min 10 s · 10 tokens"


def test_the_page_adds_recipes_only_outside_simple_mode_and_names_the_chat_from_the_server():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    assert re.search(r"currentMode\(\)\s*===\s*\"simple\"\s*\?\s*\[\]\s*:\s*recipeChoices\(composer\)", source)
    assert "executor_label" in source
    model = (JS / "new-session-model.js").read_text(encoding="utf-8")
    assert "export function recipeChoices" in model
    block = model[model.index("export function recipeChoices"):]
    block = block[:block.index("export function orderExecutorChoices")]
    assert "New session" not in block and "Nueva sesión" not in block and "t(" not in block   # no visible text of its own


# --------------------------------------------------------------------------- criterion 7: the real page in a fake DOM

MENU = r"""
  const t0 = await import(__I18N__);
  const t = t0.t;
  const codexRow = { id: "codex_cli", enabled: true, available: true, quota: { windows: [] }, reason: null };
  const option = (id, surface, extra = {}) => ({ executor_id: id, surface, mode: "automatic", available: true, models: ["gpt-test"],
    efforts: [], effort_states: {}, effort_refused: {}, model_states: { "gpt-test": "checked" }, model_refused: [], ...extra });
  api.connections = [codexRow];
  api.executors = [option("codex_cli", "codex_cli"),
    option("recipe_fakeagent", "recipe_cli", { mode: "manual", label: "Fake agent", models: ["fake-model-1"],
      model_states: { "fake-model-1": "checked" } })];
  const menuRows = (root) => allElements(root).filter((node) => node.getAttribute?.("data-executor"))
    .map((node) => ({ id: node.getAttribute("data-executor"), text: node.textContent.replace(/\s+/g, " ").trim() }));
  const openExecutorScreen = async (root) => {
    if (byId(root, "ns-mode-select")) {
      await chooseMode(root, "single");
      await waitUntil(() => Boolean(byClass(root, "ns-plus")), 5000, "single session box");
      click(byClass(root, "ns-plus"));
      await waitUntil(() => Boolean(buttonNamed(root, t("new_session.use_executor"))), 5000, "executor entry");
      click(buttonNamed(root, t("new_session.use_executor")));
    }
    await waitUntil(() => Boolean(byId(root, "ns-executor-trigger")), 5000, "executor session");
    await waitUntil(() => menuRows(root).length > 0, 5000, "app rows");
    await waitUntil(() => calls.some((call) => call.path === "/gui/api/composer/executors"), 5000, "the composer list");
    await pause(250);
  };
"""


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_advanced_mode_lists_the_recipe_at_the_end_of_the_app_menu_and_simple_mode_does_not(lang):
    out = run_folder_scene(MENU + r"""
      const result = {};
      for (const mode of ["advanced", "simple"]) {
        const root = await mount(__LANG__, mode);
        await openExecutorScreen(root);
        result[mode] = menuRows(root);
        render(null, root);
      }
      console.log(JSON.stringify(result));
    """.replace("__LANG__", json.dumps(lang)))
    advanced, simple = out["advanced"], out["simple"]
    assert [row["id"] for row in advanced] == ["codex_cli", "recipe_fakeagent"]       # the recipe goes last
    assert "Fake agent" in advanced[1]["text"] and "recipe_fakeagent" not in advanced[1]["text"]
    assert [row["id"] for row in simple] == ["codex_cli"]


@needs_node
def test_choosing_the_recipe_row_selects_it_with_its_model_and_names_the_pill():
    out = run_folder_scene(MENU + r"""
      const root = await mount("en", "advanced");
      await openExecutorScreen(root);
      const row = () => allElements(root).find((node) => node.getAttribute?.("data-executor") === "recipe_fakeagent");
      click(row());
      const choice = () => allElements(root).find((node) => node.localName === "input"
        && node.getAttribute("data-kind") === "model" && node.getAttribute("data-value") === "fake-model-1");
      await waitUntil(() => Boolean(choice()), 5000, "the recipe's models");
      click(choice());
      await waitUntil(() => byId(root, "ns-executor-trigger").textContent.includes("fake-model-1"), 5000, "model chosen");
      console.log(JSON.stringify({ pill: byId(root, "ns-executor-trigger").getAttribute("title"),
        where: byClass(root, "ns-where")?.textContent ?? "", unknown: t("app.name.unknown") }));
      render(null, root);
    """)
    assert out["pill"].startswith("Fake agent") and "fake-model-1" in out["pill"]
    assert out["unknown"] not in out["pill"] and "recipe_fakeagent" not in out["pill"]


REQUEST = r"""
  const recipeRequest = (extra = {}) => ({ title: "Read module", objective: "Read module", executor_id: "recipe_fakeagent",
    executor_label: "Fake agent", model: "fake-model-1", effort: null, folder_id: null, ...extra });
"""


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_a_reopened_recipe_chat_shows_the_recipe_name_not_unknown_and_only_its_time_without_usage(mode):
    out = scene(REQUEST + r"""
      freeze();
      const T = Date.now() - 600000;
      const recipeDone = (request) => statusOf(T, { state: "submitted", status: "submitted",
        attempts: [{ outcome: "submitted", created_at: iso(T + 250000) }] },
        { latest_result: { summary: "Read the module.", attempt: 1, ref: "result://" + TASK_ID + "/1" }, request });
      api.routes["GET " + STATUS_PATH] = () => reply(recipeDone(recipeRequest()));
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "en", mode: __MODE__ });
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the answer");
      await pause(100);
      const named = { pill: executorPill(root).getAttribute("title"), where: where(root), state: stateText(root) };
      render(null, root);
      // The removed recipe: the server says the id; the chat shows it, still not «unknown».
      api.routes["GET " + STATUS_PATH] = () => reply(recipeDone(recipeRequest({ executor_label: "recipe_fakeagent" })));
      const second = await reopen("#new/exec/" + TASK_ID, { lang: "en", mode: __MODE__ });
      await waitFor(() => Boolean(byClass(second, "ns-executor-response")), "the answer again");
      await pause(100);
      const removed = { pill: executorPill(second).getAttribute("title") };
      render(null, second);
      // An older server sends no label: the page falls back to the app names it knows (a known app keeps its name).
      api.routes["GET " + STATUS_PATH] = () => reply(recipeDone(recipeRequest({ executor_label: undefined, executor_id: "codex_cli", model: "gpt-test" })));
      const third = await reopen("#new/exec/" + TASK_ID, { lang: "en", mode: __MODE__ });
      await waitFor(() => Boolean(byClass(third, "ns-executor-response")), "the answer of a house app");
      await pause(100);
      const house = { pill: executorPill(third).getAttribute("title") };
      render(null, third);
      console.log(JSON.stringify({ named, removed, house, unknown: t("app.name.unknown"), console: consoleProblems }));
    """.replace("__MODE__", json.dumps(mode)))
    assert out["named"]["pill"] == "Fake agent · fake-model-1"
    assert out["named"]["where"].endswith("Fake agent · fake-model-1")
    assert out["named"]["state"] == "Done · 4 min 10 s"                      # no usage: only the time
    assert out["removed"]["pill"] == "recipe_fakeagent · fake-model-1"
    assert out["house"]["pill"] == "Codex · gpt-test"
    assert out["unknown"] not in out["named"]["pill"] + out["removed"]["pill"] + out["house"]["pill"]
    assert out["console"] == []
