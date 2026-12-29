# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""CI-T16: what the person chooses in a menu is never replaced by the app or the model the box starts with.

Preact runs a ``useEffect`` a moment after its draw: the next frame in a browser, 100 ms later in Node. The box chose its first
app and model there, so a choice made between the draw that enables the rows and that moment was lost. The clicks below land in
the same turn as that draw, before any timer, so the order does not depend on the machine's speed."""
from __future__ import annotations

import json
import shutil

import pytest

from tests.test_gui_executor_send_approves import scene

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

APPS = r"""
  api.connections = [{ id: "claude_cli", enabled: true, available: true }, codex(null)];
  api.executors = [{ executor_id: "claude_cli", available: true, models: ["first-model"], efforts: [] },
    { executor_id: "codex_cli", available: true, models: ["gpt-first", "gpt-test"], efforts: [] }];
  const row = (root, id) => allElements(root).find((node) => node.getAttribute?.("data-executor") === id
    && node.getAttribute("aria-disabled") !== "true");
  const model = (root, value) => allElements(root).find((node) => node.localName === "input" && node.getAttribute("data-value") === value);
  const drawn = async (find) => {   // only microtasks: a page's timer cannot run before the click
    for (let turn = 0; turn < 2000; turn += 1) { const node = find(); if (node) return node; await null; }
    throw new Error("Not drawn in the same turn");
  };
  const option = (root, text) => allElements(root).find((node) => node.localName === "button" && hasClass(node, "ns-auto-option")
    && !node.disabled && node.textContent.includes(text));
  const pillText = (root) => { const pill = byId(root, "ns-executor-trigger"); return pill.getAttribute("title") || pill.textContent; };   // UX-T33: the title has the app too
"""


@needs_node
@pytest.mark.parametrize("late", ["/gui/api/connections", "/gui/api/composer/executors"])
def test_an_app_chosen_as_soon_as_the_rows_can_be_used_is_not_replaced_by_the_first_one(late):
    out = scene(APPS + r"""
      const LATE = __LATE__;
      let answer = null;
      api.routes["GET " + LATE] = () => new Promise((resolve) => {
        answer = () => resolve(reply(LATE.endsWith("connections") ? { connections: api.connections } : { executors: api.executors }));
      });
      const root = await mount("en");
      const before = { pill: pillText(root), rows: Boolean(row(root, "codex_cli")) };
      answer();
      click(await drawn(() => row(root, "codex_cli")));
      click(await drawn(() => model(root, "gpt-test")));
      await pause(150);                   // past the page's own effects
      const chosen = pillText(root);
      await ready(root, "Fix the page title");
      submit(root);
      await waitUntil(() => launches().length === 1, 5000, "the launch");
      const { executor_id, model: sent } = launches()[0].body;
      console.log(JSON.stringify({ before, chosen, sent: [executor_id, sent] }));
      render(null, root);
    """.replace("__LATE__", json.dumps(late)))
    assert out["before"] == {"pill": "Choose an app", "rows": False}
    assert out["chosen"] == "Codex · gpt-test" and out["sent"] == ["codex_cli", "gpt-test"]


@needs_node
def test_a_model_chosen_as_soon_as_its_app_lists_them_is_not_replaced_by_the_first_one():
    """The app comes from the menu of the session with a model, so its box opens without a model."""
    out = scene(APPS + r"""
      const root = await mount("en", "advanced");
      await chooseMode(root, "single");
      await waitUntil(() => Boolean(option(root, "Codex")), 5000, "Codex in the menu");
      let answer = null;
      api.routes["GET /gui/api/composer/executors"] = () => new Promise((resolve) => {
        answer = () => resolve(reply({ executors: api.executors }));
      });
      click(option(root, "Codex"));
      await waitUntil(() => Boolean(answer) && Boolean(byId(root, "ns-executor-trigger")), 5000, "the box of the app");
      await pause(150);
      const before = pillText(root);
      answer();
      click(await drawn(() => row(root, "codex_cli")));
      click(await drawn(() => model(root, "gpt-test")));
      await pause(150);
      console.log(JSON.stringify({ before, chosen: pillText(root) }));
      render(null, root);
    """)
    assert out == {"before": "Codex", "chosen": "Codex · gpt-test"}


@needs_node
def test_a_model_without_an_app_chosen_as_soon_as_it_is_listed_is_not_replaced_by_the_first_one():
    out = scene(APPS + r"""
      api.connections.push({ id: "gemini", enabled: true, available: true });
      const root = await mount("en", "advanced");
      await openExecutor(root, "codex_cli", "gpt-test");
      const answers = [];
      api.routes["POST /gui/api/runs/preview"] = () => new Promise((resolve) => answers.push(() => resolve(reply({ routing: {
        catalog_models: [{ id: "cloud-first", provider: "gemini" }, { id: "cloud-second", provider: "gemini" }],
        steps: [{ step_id: "answer", model_options: ["cloud-first", "cloud-second"] }] } }))));
      click(option(root, "Gemini"));
      const name = () => byId(root, "ns-single-model-trigger")?.textContent;
      await waitUntil(() => answers.length === 2 && Boolean(name()), 5000, "the box of the model");
      await pause(150);
      const before = name();
      answers.forEach((answer) => answer());
      click(await drawn(() => option(root, "cloud-second")));
      await pause(150);
      console.log(JSON.stringify({ before, chosen: name() }));
      render(null, root);
    """)
    assert out == {"before": "Choose a model", "chosen": "Gemini · cloud-second"}


@needs_node
def test_without_a_choice_the_box_still_starts_with_the_first_active_app():
    out = scene(APPS + r"""
      const root = await mount("en");
      await pause(150);
      console.log(JSON.stringify(pillText(root)));
      render(null, root);
    """)
    assert out == "Claude · first-model"
