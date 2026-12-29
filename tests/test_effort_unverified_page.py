"""EXA-T20b part B: the effort list says in one line that some levels were never tried (UX-T34) and hides refused levels. UX-T33: it is one list, of the chosen app's
model, and a level that is not offered becomes the nearest one of that model."""
from __future__ import annotations

import json

from multiagent.gui import STATIC_DIR

from tests.test_ux_t08 import APPS_ONLY, needs_node, run_node, run_scene

OPEN_MODEL = r"""
  await waitUntil(() => Boolean(byId("ns-executor-trigger")) && allByClass("ns-app-row").length === 2, 5000, "the app screen");
  click(byId("ns-executor-trigger"));
  const row = (id) => allByClass("ns-app-row").find((n) => n.getAttribute("data-executor") === id);
  await waitUntil(() => row("codex_cli").getAttribute("aria-disabled") !== "true", 5000, "options");
  const model = () => byId("ns-executor-model") && allElements(byId("ns-executor-model")).find((n) => n.getAttribute?.("data-value") === "%s");
  if (!model()) click(row("codex_cli"));                    // Claude is the chosen app, so its models are already open
  await waitUntil(() => Boolean(model()), 5000, "the models of the app");
  if (!model().checked) click(model());
  await waitUntil(() => model().checked, 5000, "the chosen model");
  const column = byClass("ns-effort-col");
  const radios = allElements(byId("ns-executor-effort")).filter((n) => n.localName === "input");
  const part = (n, tag) => n.parentNode.childNodes.find((item) => item.localName === tag)?.textContent.trim() || "";
  console.log(JSON.stringify({ values: radios.map((n) => n.getAttribute("data-value")), labels: radios.map((n) => part(n, "span")),
    tags: radios.map((n) => part(n, "small")), checked: radios.filter((n) => n.checked).map((n) => n.getAttribute("data-value")),
    tried: byClass("ns-effort-untried", column)?.textContent.trim() || "", why: byClass("ns-effort-note", column).textContent.trim(), pill: byId("ns-executor-trigger").textContent.trim(),
    note: byClass("ns-picker-refused-effort", column)?.textContent.trim() || null }));
"""

EXECUTORS = """[
  { executor_id: "claude_cli", available: true, models: ["claude-m"], efforts: [] },
  { executor_id: "codex_cli", available: true, models: ["gpt-a", "gpt-b"], efforts: ["low", "high", "xhigh"],
    effort_states: { low: "checked", high: "unverified", xhigh: "unverified" }, effort_refused: { "gpt-a": ["xhigh"] } }]"""


@needs_node
def test_a_model_with_no_levels_offers_none_and_says_why():
    out = run_scene(OPEN_MODEL % "claude-m", connections=APPS_ONLY, executors=EXECUTORS)
    assert out == {"values": [], "labels": [], "tags": [], "checked": [], "pill": "claude-m", "note": None, "tried": "",
                   "why": "This model does not let you choose the level: it uses its own."}


@needs_node
def test_one_line_speaks_of_the_untried_levels_and_refused_ones_are_not_offered():
    en = run_scene(OPEN_MODEL % "gpt-a", connections=APPS_ONLY, executors=EXECUTORS)
    assert en["values"] == ["low", "high"]
    assert en["labels"] == ["Low", "High"] and en["tags"] == ["", ""]
    assert en["tried"] == "Some levels are tried the first time you use them."
    assert en["checked"] == ["low"] and en["pill"] == "gpt-a · Low"
    assert en["why"] == "This model does not have Normal. It uses Low."
    assert en["note"] == "Codex refused Extra with gpt-a; it is no longer offered for this model."
    other = run_scene(OPEN_MODEL % "gpt-b", connections=APPS_ONLY, executors=EXECUTORS)      # refused for gpt-a only
    assert other["values"] == ["low", "high", "xhigh"] and other["tags"] == ["", "", ""] and other["tried"] == en["tried"]
    assert other["note"] is None


@needs_node
def test_the_line_and_the_note_exist_in_spanish():
    es = run_scene(OPEN_MODEL % "gpt-a", connections=APPS_ONLY, executors=EXECUTORS, lang="es")
    assert es["labels"] == ["Bajo", "Alto"] and es["tried"] == "Algunos niveles se prueban la primera vez que los usas."
    assert es["why"] == "Este modelo no tiene Normal. Se usa Bajo."
    assert es["note"] == "Codex rechazó Extra con gpt-a; ya no se ofrece para este modelo."


@needs_node
def test_a_level_refused_for_another_model_is_still_offered():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const ctx = (model) => ({ executorId: "codex_cli", models: ["gpt-a", "gpt-b"], efforts: ["low", "xhigh"],
        effortRefused: { "gpt-a": ["xhigh"] }, effortStates: { xhigh: "unverified" }, wanted: "low",
        selected: { executorId: "codex_cli", model } });
      const panel = (model) => m.executorPanel(ctx(model));
      console.log(JSON.stringify({
        a: panel("gpt-a").efforts.map((e) => e.value), aRefused: panel("gpt-a").refused,
        b: panel("gpt-b").efforts.map((e) => e.value), bRefused: panel("gpt-b").refused,
        pickRefused: m.pickExecutorChoice(ctx("gpt-a"), "effort", "xhigh"),
        pickOffered: m.pickExecutorChoice(ctx("gpt-b"), "effort", "xhigh"),
      }));
    """.replace("__MODEL__", json.dumps((STATIC_DIR / "js" / "new-session-model.js").as_uri())))
    assert out["a"] == ["low"] and out["aRefused"] == ["xhigh"]
    assert out["b"] == ["low", "xhigh"] and out["bRefused"] == []
    assert out["pickRefused"] is None
    assert out["pickOffered"] == {"model": "gpt-b", "effort": "xhigh", "level": "xhigh", "done": True}


@needs_node
def test_the_small_text_of_each_level_is_decided_in_one_place():
    out = run_node(r"""
      const m = await import(__PICKER__);
      const { setLanguage } = await import(__I18N__);
      const list = (chosen) => ["low", "medium", "high"].map((value) => ({ value, label: value, checked: value === chosen, unverified: value === "high" }));
      const tags = (efforts) => m.effortRows(efforts).map((item) => [item.value, item.tag]);
      setLanguage("en");
      const seen = { plain: tags(list("low")), recommendedInUse: tags(list("medium")), alone: tags(list("low").slice(1, 2)),
        unverifiedNormal: tags([{ value: "medium", label: "Normal", unverified: true }, { value: "low", label: "Low" }]),
        kept: m.effortRows(list("low"))[0], empty: m.effortRows([]), missing: m.effortRows(undefined) };
      setLanguage("es");
      console.log(JSON.stringify({ ...seen, spanish: tags(list("low")) }));
    """)
    assert out["plain"] == [["low", ""], ["medium", "recommended"], ["high", ""]]
    assert out["recommendedInUse"] == [["low", ""], ["medium", ""], ["high", ""]]
    assert out["alone"] == [["medium", ""]]
    assert out["unverifiedNormal"] == [["medium", ""], ["low", ""]]
    assert out["kept"] == {"value": "low", "label": "low", "checked": True, "unverified": False, "tag": ""}
    assert out["empty"] == [] and out["missing"] == []
    assert out["spanish"] == [["low", ""], ["medium", "recomendado"], ["high", ""]]


@needs_node
def test_a_chosen_level_that_is_refused_later_becomes_the_nearest_one_everywhere():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const base = { executorId: "codex_cli", models: ["gpt-a", "gpt-b"], efforts: ["low", "medium", "high"], wanted: "high",
        effortStates: { high: "unverified" }, selected: { executorId: "codex_cli", model: "gpt-a" } };
      const before = { ...base, effortRefused: {} };
      const after = { ...base, effortRefused: { "gpt-a": ["high"] } };
      const other = { ...after, selected: { ...base.selected, model: "gpt-b" } };
      const seen = (ctx) => { const { model, effort } = m.settleChoice(ctx); const panel = m.executorPanel(ctx);
        return { effort, body: m.executorLaunchBody("t", "codex_cli", model, effort).effort, pill: m.executorChoiceParts(ctx),
          checked: panel.efforts.filter((e) => e.checked).map((e) => e.value), note: panel.note }; };
      console.log(JSON.stringify({ before: seen(before), after: seen(after), other: seen(other) }));
    """.replace("__MODEL__", json.dumps((STATIC_DIR / "js" / "new-session-model.js").as_uri())))
    assert out["before"] == {"effort": "high", "body": "high", "pill": ["gpt-a", "High"], "checked": ["high"], "note": ""}
    assert out["after"] == {"effort": "medium", "body": "medium", "pill": ["gpt-a", "Normal"], "checked": ["medium"],
                            "note": "This model goes up to Normal."}
    assert out["other"] == {**out["before"], "pill": ["gpt-b", "High"]}   # refused only for gpt-a
