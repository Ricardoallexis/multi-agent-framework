# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T20d part B: the app panel offers the models the app has not confirmed in a group of their own, takes a model a person
types in «Other model…» (not for agy), and says so when the app refused a typed name in its version."""
from __future__ import annotations

import json

from multiagent.gui import STATIC_DIR

from tests.test_ux_t08 import needs_node, run_node, run_scene

URIS = {"__MODEL__": STATIC_DIR / "js" / "new-session-model.js", "__PICKER__": STATIC_DIR / "js" / "model-picker-model.js",
        "__I18N__": STATIC_DIR / "js" / "i18n.js"}


def run_pure(body: str) -> dict:
    for name, path in URIS.items():
        body = body.replace(name, json.dumps(path.as_uri()))
    return run_node(body)


CONNECTIONS = """[
  { id: "claude_cli", enabled: true, available: true },
  { id: "codex_cli", enabled: true, available: true },
  { id: "antigravity_cli", enabled: true, available: true }]"""

EXECUTORS = """[
  { executor_id: "claude_cli", available: true, models: ["claude-m"], efforts: [] },
  { executor_id: "codex_cli", available: true, models: ["gpt-a", "gpt-b", "gpt-typed"], efforts: ["low"],
    model_states: { "gpt-a": "checked", "gpt-b": "checked", "gpt-typed": "unverified" }, model_refused: ["gpt-bad"] },
  { executor_id: "antigravity_cli", available: true, models: ["gem-low", "gem-high"], efforts: ["low", "high"],
    model_states: { "gem-low": "checked", "gem-high": "checked" }, model_refused: [] }]"""

OPEN = r"""
  await waitUntil(() => Boolean(byId("ns-executor-trigger")) && allByClass("ns-app-row").length === 3, 5000, "the app screen");
  click(byId("ns-executor-trigger"));
  const row = (id) => allByClass("ns-app-row").find((n) => n.getAttribute("data-executor") === id);
  await waitUntil(() => row("codex_cli").getAttribute("aria-disabled") !== "true", 5000, "options");
  click(row("%s"));
  await waitUntil(() => Boolean(byId("ns-executor-panel")), 5000, "the panel");
  const panel = byId("ns-executor-panel");
  const radiosOf = (scope) => scope ? allElements(scope).filter((n) => n.localName === "input" && n.getAttribute("data-kind") === "model") : [];
  const legend = (scope) => scope ? allElements(scope).find((n) => n.localName === "legend")?.textContent.trim() || null : null;
  const field = () => byId("ns-executor-other-model");
  const typeInto = async (value) => { const f = field(); f.value = value; f.emit("input", { target: f, currentTarget: f }); await pause(); };
  const useButton = () => byClass("ns-executor-other-use", panel);
"""

SHOW = OPEN + r"""
  console.log(JSON.stringify({
    checked: radiosOf(byId("ns-executor-model")).map((n) => n.getAttribute("data-value")),
    unverified: radiosOf(byId("ns-executor-model-unverified")).map((n) => n.getAttribute("data-value")),
    heading: legend(byId("ns-executor-model")), groupHeading: legend(byId("ns-executor-model-unverified")),
    label: field() ? allElements(panel).find((n) => n.localName === "label" && n.getAttribute("for") === "ns-executor-other-model")?.textContent.trim() : null,
    field: Boolean(field()), use: useButton()?.textContent.trim() || null,
  }));
"""


@needs_node
def test_unverified_models_have_a_group_of_their_own_with_the_other_model_field():
    out = run_scene(SHOW % "codex_cli", connections=CONNECTIONS, executors=EXECUTORS)
    assert out == {"checked": ["gpt-a", "gpt-b"], "unverified": ["gpt-typed"], "heading": "Model",
                   "groupHeading": "Tried the first time you use them",
                   "label": "Other model…", "field": True, "use": "Use"}


@needs_node
def test_the_group_and_the_field_exist_in_spanish():
    out = run_scene(SHOW % "codex_cli", connections=CONNECTIONS, executors=EXECUTORS, lang="es")
    assert out["groupHeading"] == "Se prueban la primera vez que los usas"
    assert out["label"] == "Otro modelo…" and out["use"] == "Usar" and out["unverified"] == ["gpt-typed"]


@needs_node
def test_agy_has_no_other_model_field_and_no_group():
    out = run_scene(SHOW % "antigravity_cli", connections=CONNECTIONS, executors=EXECUTORS)
    assert out["field"] is False and out["groupHeading"] is None and out["unverified"] == []


@needs_node
def test_a_valid_typed_name_launches_with_that_model():
    out = run_scene(OPEN % "codex_cli" + r"""
      const base = globalThis.fetch;
      const posts = [];
      globalThis.fetch = async (path, options = {}) => {
        if (path === "/gui/api/executors/launch" && options.method === "POST") {
          posts.push(JSON.parse(options.body));
          return reply({ task_id: "task-1", launch: { outcome: "started" }, status: { task: { state: "running", status: "running", sessions: [], attempts: [] } } });
        }
        if (path === "/gui/api/executors/launch/task-1") return reply({ task: { state: "running", status: "running", sessions: [], attempts: [] } });
        return base(path, options);
      };
      await typeInto("  brand-new-model  ");
      const ready = !useButton().disabled;
      click(useButton());
      await waitUntil(() => byId("ns-executor-trigger").textContent.includes("brand-new-model"), 5000, "the pill names the typed model");
      const pill = byId("ns-executor-trigger").textContent.trim();
      click(byId("ns-executor-trigger"));
      const input = byId("ns-composer-input");
      input.value = "Fix the page title";
      input.emit("input", { target: input, currentTarget: input });
      await waitUntil(() => !byClass("ns-send").disabled, 5000, "the arrow is ready");
      byClass("ns-composer").emit("submit", { target: byClass("ns-composer") });
      await waitUntil(() => posts.length > 0, 5000, "launch");
      console.log(JSON.stringify({ ready, pill, model: posts[0].model, executor: posts[0].executor_id }));
    """, connections=CONNECTIONS, executors=EXECUTORS)
    assert out["ready"] is True and "brand-new-model" in out["pill"]
    assert out["model"] == "brand-new-model" and out["executor"] == "codex_cli"


@needs_node
def test_a_name_with_a_bad_shape_cannot_be_used():
    out = run_scene(OPEN % "codex_cli" + r"""
      const seen = {};
      for (const name of ["", "two words", "a..b", "x".repeat(81), "bad;name", ".leading"]) {
        await typeInto(name);
        seen[name.slice(0, 12)] = useButton().disabled;
      }
      await typeInto("good-name_1.2:x@y/z+w");
      seen.good = useButton().disabled;
      console.log(JSON.stringify(seen));
    """, connections=CONNECTIONS, executors=EXECUTORS)
    assert out == {"": True, "two words": True, "a..b": True, "xxxxxxxxxxxx": True, "bad;name": True, ".leading": True, "good": False}


@needs_node
def test_a_name_the_app_refused_in_this_version_shows_the_note_and_cannot_be_used():
    code = r"""
      await typeInto("gpt-bad");
      console.log(JSON.stringify({ note: byClass("ns-picker-refused-model", panel)?.textContent.trim() || null, disabled: useButton().disabled,
        offered: radiosOf(panel).map((n) => n.getAttribute("data-value")) }));
    """
    en = run_scene(OPEN % "codex_cli" + code, connections=CONNECTIONS, executors=EXECUTORS)
    assert en["note"] == "Codex refused the model gpt-bad in this version." and en["disabled"] is True
    assert "gpt-bad" not in en["offered"]
    es = run_scene(OPEN % "codex_cli" + code, connections=CONNECTIONS, executors=EXECUTORS, lang="es")
    assert es["note"] == "Codex rechazó el modelo gpt-bad en esta versión."
    clean = run_scene(OPEN % "codex_cli" + r"""
      await typeInto("gpt-fine");
      console.log(JSON.stringify({ note: byClass("ns-picker-refused-model", panel)?.textContent.trim() || null, disabled: useButton().disabled }));
    """, connections=CONNECTIONS, executors=EXECUTORS)
    assert clean == {"note": None, "disabled": False}


@needs_node
def test_the_page_logic_for_typed_models_lives_in_one_place():
    out = run_pure(r"""
      const m = await import(__MODEL__);
      const p = await import(__PICKER__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const base = { executorId: "codex_cli", models: ["gpt-a", "gpt-typed"], efforts: ["low"],
        modelStates: { "gpt-a": "checked", "gpt-typed": "unverified" }, modelRefused: ["gpt-bad"], wanted: "medium",
        selected: { executorId: "codex_cli", model: "gpt-a" } };
      const withModel = (model, extra = {}) => ({ ...base, ...extra, selected: { ...base.selected, model } });
      const panel = m.executorPanel(withModel("my-new"));
      const old = { ...base, modelStates: undefined, modelRefused: undefined };
      console.log(JSON.stringify({
        shape: ["a", "a-b_1.2:x@y/z+w", "", "-a", "a b", "a..b", "x".repeat(80), "x".repeat(81), 4].map((v) => m.validModelName(v)),
        usable: [m.usableModel(base, "my-new"), m.usableModel(base, "gpt-bad"), m.usableModel(base, "bad name"), m.usableModel(base, "gpt-a")],
        panelModels: panel.models.map((e) => [e.value, e.checked, Boolean(e.unverified)]),
        pickTyped: m.pickExecutorChoice(base, "model", "my-new"), pickRefused: m.pickExecutorChoice(base, "model", "gpt-bad"),
        pickBad: m.pickExecutorChoice(base, "model", "a..b"),
        pill: m.executorChoiceParts(withModel("my-new")), pillRefused: m.executorChoiceParts(withModel("gpt-bad")),
        oldPick: m.pickExecutorChoice(old, "model", "my-new"), oldUsable: m.usableModel(old, "my-new"),
        retired: [m.usableModel({ ...base, modelRetired: ["gpt-was"] }, "gpt-was"), m.pickExecutorChoice({ ...base, modelRetired: ["gpt-was"] }, "model", "gpt-was"),
          m.executorChoiceParts(withModel("gpt-was", { modelRetired: ["gpt-was"] })), m.usableModel({ ...base, modelRetired: ["gpt-was"] }, "my-new")],
        agyPick: m.pickExecutorChoice({ ...base, variants: [{ base: "gem", efforts: ["low"] }] }, "model", "my-new"),
        split: p.panelModels([{ value: "a" }, { value: "b", unverified: true }]), empty: p.panelModels(undefined),
      }));
    """)
    assert out["shape"] == [True, True, False, False, False, False, True, False, False]
    assert out["usable"] == [True, False, False, True]
    assert out["panelModels"] == [["gpt-a", False, False], ["gpt-typed", False, True], ["my-new", True, True]]
    assert out["pickTyped"] == {"model": "my-new", "effort": "low", "level": "", "done": False}
    assert out["pickRefused"] is None and out["pickBad"] is None
    assert out["pill"] == ["my-new", "Low"] and out["pillRefused"] == ["gpt-bad"]      # MOD-T11: the chosen one stays, also refused
    assert out["retired"] == [False, None, ["gpt-was"], True]      # MOD-T11: one the app had and has no more is not one the person typed
    assert out["oldPick"] is None and out["oldUsable"] is False    # an app that sends no model_states keeps today's rule
    assert out["agyPick"] is None                                    # agy's models are its own groups
    assert out["split"] == {"checked": [{"value": "a"}], "unverified": [{"value": "b", "unverified": True}]}
    assert out["empty"] == {"checked": [], "unverified": []}
