"""EXA-T20b part B: the effort list of an app panel shows «not checked» marks and hides refused levels."""
from __future__ import annotations

import json

from multiagent.gui import STATIC_DIR

from tests.test_ux_t08 import APPS_ONLY, needs_node, run_node, run_scene

OPEN_CODEX = r"""
  await waitUntil(() => Boolean(byId("ns-executor-trigger")) && allByClass("ns-app-row").length === 2, 5000, "the app screen");
  click(byId("ns-executor-trigger"));
  const row = (id) => allByClass("ns-app-row").find((n) => n.getAttribute("data-executor") === id);
  await waitUntil(() => row("codex_cli").getAttribute("aria-disabled") !== "true", 5000, "options");
  click(row("%s"));
  await waitUntil(() => Boolean(byId("ns-executor-panel")), 5000, "the panel");
  const panel = byId("ns-executor-panel");
  const radios = byId("ns-executor-effort") ? allElements(byId("ns-executor-effort")).filter((n) => n.localName === "input") : [];
  const labels = radios.map((n) => n.parentNode.textContent.trim());
  console.log(JSON.stringify({ labels, values: radios.map((n) => n.getAttribute("data-value")),
    note: byClass("ns-picker-refused-effort", panel)?.textContent.trim() || null }));
"""

EXECUTORS = """[
  { executor_id: "claude_cli", available: true, models: ["claude-m"], efforts: [] },
  { executor_id: "codex_cli", available: true, models: ["gpt-a", "gpt-b"], efforts: ["low", "high", "xhigh"],
    effort_states: { low: "checked", high: "unverified", xhigh: "unverified" }, effort_refused: { "gpt-a": ["xhigh"] } }]"""


@needs_node
def test_app_default_comes_first_even_with_no_levels():
    out = run_scene(OPEN_CODEX % "claude_cli", connections=APPS_ONLY, executors=EXECUTORS)
    assert out == {"labels": ["App default"], "values": [""], "note": None}


@needs_node
def test_unverified_levels_carry_the_mark_and_refused_ones_are_not_offered():
    en = run_scene(OPEN_CODEX % "codex_cli", connections=APPS_ONLY, executors=EXECUTORS)
    assert en["values"] == ["", "low", "high"]
    assert en["labels"] == ["App default", "Low", "High · not checked"]
    assert en["note"] == "Codex refused Extra high with gpt-a; it is no longer offered for this model."


@needs_node
def test_the_marks_and_the_note_exist_in_spanish():
    es = run_scene(OPEN_CODEX % "codex_cli", connections=APPS_ONLY, executors=EXECUTORS, lang="es")
    assert es["labels"][0] == "Predeterminado de la app" and es["labels"][1:2] == ["Bajo"]
    assert es["labels"][2].endswith(" · sin comprobar") and not es["labels"][1].endswith("sin comprobar")
    assert es["note"].startswith("Codex rechazó ") and es["note"].endswith(" con gpt-a; ya no se ofrece para este modelo.")


@needs_node
def test_a_level_refused_for_another_model_is_still_offered():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const ctx = (model) => ({ executorId: "codex_cli", models: ["gpt-a", "gpt-b"], efforts: ["low", "xhigh"],
        effortRefused: { "gpt-a": ["xhigh"] }, effortStates: { xhigh: "unverified" },
        selected: { executorId: "codex_cli", model, effort: "" } });
      const panel = (model) => m.executorPanel(ctx(model));
      console.log(JSON.stringify({
        a: panel("gpt-a").efforts.map((e) => e.value), aRefused: panel("gpt-a").refused,
        b: panel("gpt-b").efforts.map((e) => e.value), bRefused: panel("gpt-b").refused,
        pickRefused: m.pickExecutorChoice(ctx("gpt-a"), "effort", "xhigh"),
        pickDefault: m.pickExecutorChoice(ctx("gpt-a"), "effort", "")?.effort,
      }));
    """.replace("__MODEL__", json.dumps((STATIC_DIR / "js" / "new-session-model.js").as_uri())))
    assert out["a"] == ["", "low", "xhigh"] and out["aRefused"] == ["xhigh"]   # panelEfforts takes the refused level off
    assert out["b"] == ["", "low", "xhigh"] and out["bRefused"] == []
    assert out["pickRefused"] is None and out["pickDefault"] == ""


@needs_node
def test_panel_efforts_filters_and_marks_in_one_place():
    out = run_node(r"""
      const m = await import(__PICKER__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const list = [{ value: "", label: "App default", checked: true }, { value: "low", label: "Low", checked: false },
        { value: "high", label: "High", checked: false, unverified: true }];
      console.log(JSON.stringify({ plain: m.panelEfforts(list), cut: m.panelEfforts(list, ["low"]), empty: m.panelEfforts([]) }));
    """)
    assert [i["label"] for i in out["plain"]["items"]] == ["App default", "Low", "High · not checked"]
    assert "refusedLevels" not in out["plain"]
    assert out["cut"]["single"]["value"] == "high" and out["cut"]["refusedLevels"] == ["low"]
    assert out["empty"] == {"items": [], "single": None}


@needs_node
def test_a_chosen_level_that_is_refused_later_becomes_the_default_everywhere():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const base = { executorId: "codex_cli", models: ["gpt-a", "gpt-b"], efforts: ["low", "high"],
        effortStates: { high: "unverified" }, selected: { executorId: "codex_cli", model: "gpt-a", effort: "high" } };
      const before = { ...base, effortRefused: {} };
      const after = { ...base, effortRefused: { "gpt-a": ["high"] } };
      const other = { ...after, selected: { ...base.selected, model: "gpt-b" } };
      console.log(JSON.stringify({
        beforeEffort: m.effectiveEffort(before), afterEffort: m.effectiveEffort(after), otherEffort: m.effectiveEffort(other),
        beforeBody: m.executorLaunchBody("t", "codex_cli", "gpt-a", m.effectiveEffort(before)).effort,
        afterBody: m.executorLaunchBody("t", "codex_cli", "gpt-a", m.effectiveEffort(after)).effort,
        beforePill: m.executorChoiceParts(before), afterPill: m.executorChoiceParts(after),
        afterChecked: m.executorPanel(after).efforts.filter((e) => e.checked).map((e) => e.value),
      }));
    """.replace("__MODEL__", json.dumps((STATIC_DIR / "js" / "new-session-model.js").as_uri())))
    assert out["beforeEffort"] == "high" and out["beforeBody"] == "high" and out["beforePill"] == ["gpt-a", "High"]
    assert out["afterEffort"] == "" and out["afterBody"] is None and out["afterPill"] == ["gpt-a", "Default"]
    assert out["otherEffort"] == "high"   # refused only for gpt-a
    assert out["afterChecked"] == [""]
