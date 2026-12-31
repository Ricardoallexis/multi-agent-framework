# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T14: simple usage shows measured limits, while advanced usage keeps its tabs."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from edge_gate import needs_edge
from tests.test_gui5_t16 import run_edge
from tests.test_gui5_t36 import SERIALIZE
from tests.test_gui9_launch import DOM_PRELUDE

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@pytest.fixture(scope="module")
def node_root(tmp_path_factory):
    root = tmp_path_factory.mktemp("ux-t14-static")
    for name in ("js", "i18n", "vendor"):
        shutil.copytree(STATIC_DIR / name, root / name)
    (root / "package.json").write_text('{"type":"module"}', encoding="utf-8")
    return root


def run_node(root, body):
    script = root / "usage-t14.mjs"
    script.write_text(body, encoding="utf-8")
    result = subprocess.run([NODE, str(script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


WALKER = r"""
const expand = (v) => {
  if (v == null || typeof v === "boolean" || typeof v === "string" || typeof v === "number") return v;
  if (Array.isArray(v)) return v.map(expand);
  if (v.type?.name === "Help") return null;
  if (typeof v.type === "function") return expand(v.type(v.props || {}));
  return { type: v.type, props: { ...v.props, children: expand(v.props?.children) } };
};
const text = (v) => v == null || typeof v === "boolean" ? "" : Array.isArray(v) ? v.map(text).join("")
  : typeof v === "object" ? text(v.props?.children) : String(v);
const all = (v) => v == null ? [] : Array.isArray(v) ? v.flatMap(all) : typeof v === "object" ? [v, ...all(v.props?.children)] : [];
"""


@needs_node
def test_simple_usage_headline_bars_missing_data_and_folds_in_both_languages(node_root):
    out = run_node(node_root, WALKER + r"""
      import { SimpleUsage } from "./js/usage.js";
      import { setLanguage } from "./js/i18n.js";
      const plans = { generated_at: "2026-12-10T20:00:00Z", apps: [
        { app: "claude", status: "ok", source: { kind: "fixture" }, windows: [
          { window: "five_hour", state: "current", used_percent: 62, resets_at: "2026-12-10T21:40:00Z" },
          { window: "weekly", state: "current", used_percent: 10 }] },
        { app: "codex", status: "ok", windows: [{ window: "weekly", state: "current", used_percent: 20 }] },
        { app: "copilot", status: "partial", windows: [{ window: "monthly", state: "current", used_percent: null }] },
      ] };
      const draw = (value) => {
        const view = expand(SimpleUsage({ plans: value, refresh: () => {} }));
        return { text: text(view), bars: all(view).filter((n) => n.props?.role === "progressbar")
          .map((n) => n.props["aria-valuetext"]),
          folds: all(view).filter((n) => n.type === "details").map((n) => ({ open: Boolean(n.props.open) })),
          buttons: all(view).filter((n) => n.type === "button").map((n) => text(n)),
          links: all(view).filter((n) => n.type === "a").map((n) => n.props.href) };
      };
      setLanguage("en"); const en = draw(plans); const empty = draw({ apps: [plans.apps[2]] });
      setLanguage("es"); const es = draw(plans); const emptyEs = draw({ apps: [plans.apps[2]] });
      console.log(JSON.stringify({ en, es, empty, emptyEs }));
    """)
    assert "Closest to the limit: Claude (Five hours), 62 % used." in out["en"]["text"]   # GUI5-T50: one line, only the closest window
    assert "Más cerca del límite: Claude (Cinco horas), 62 % usado." in out["es"]["text"]
    assert "Renews " in out["en"]["text"] and "Se renueva " in out["es"]["text"]
    assert len(out["en"]["bars"]) == len(out["es"]["bars"]) == 3
    assert all("used (" in value and "left)" in value for value in out["en"]["bars"])
    assert all("usado (queda" in value for value in out["es"]["bars"])
    for sample in (out["empty"], out["emptyEs"]):
        assert sample["bars"] == []
        assert "%" not in sample["text"] and "No data" not in sample["text"] and "Sin datos" not in sample["text"]
        assert sample["folds"] == [] and sample["links"] == []   # GUI5-T50: no «Work at the same time» fold or link any more
    assert any("More detail" in text for text in out["en"]["buttons"]) and any("Más detalle" in text for text in out["es"]["buttons"])


@needs_node
def test_simple_refresh_is_secondary_and_calls_refresh_once(node_root):
    out = run_node(node_root, WALKER + r"""
      import { SimpleUsage } from "./js/usage.js";
      import { setLanguage } from "./js/i18n.js";
      setLanguage("en");
      let calls = 0;
      const view = expand(SimpleUsage({ plans: { generated_at: new Date(Date.now() - 120000).toISOString(), apps: [] },
        refresh: () => { calls += 1; } }));
      const buttons = all(view).filter((node) => node.type === "button");
      buttons[0].props.onClick();
      console.log(JSON.stringify({ calls, buttons: buttons.map((node) => ({ text: text(node), className: node.props.class,
        aria: node.props["aria-label"] })), text: text(view) }));
    """)
    assert out["calls"] == 1
    assert len(out["buttons"]) == 2   # the reload and, since GUI5-T50, the «More detail» disclosure button
    assert all("secondary" in button["className"] for button in out["buttons"])
    assert out["buttons"][0]["text"] == "↻" and out["buttons"][0]["aria"]
    assert "Updated 2 min ago" in out["text"]
    assert "Refresh" not in out["text"]


@needs_node
def test_usage_mount_keeps_advanced_tabs_and_folds_simple_sections(node_root):
    out = run_node(node_root, DOM_PRELUDE + r"""
      const { setCurrentMode } = await import("./js/gui-mode.js");
      const { setLanguage } = await import("./js/i18n.js");
      const { render, html } = await import("./vendor/htm-preact-standalone.module.js");
      const { Usage } = await import("./js/usage.js");
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      const plans = { generated_at: new Date().toISOString(), apps: [
        { app: "codex", status: "ok", windows: [{ window: "weekly", state: "current", used_percent: 62 }] },
      ] };
      globalThis.fetch = async (path) => reply(path === "/gui/api/usage/plans" ? plans : {});
      setLanguage("en");
      const cases = [];
      for (const mode of ["simple", "advanced"]) {
        setCurrentMode(mode);
        location._hash = "#usage";
        const root = document.createElement("div");
        render(html`<${Usage} token="fake" />`, root);
        await waitUntil(() => root.textContent.includes("Codex"), 5000, "usage result");
        const nodes = allElements(root);
        cases.push({ mode, text: root.textContent,
          primary: nodes.filter((node) => node.localName === "button" && hasClass(node, "btn")
            && !hasClass(node, "secondary") && !hasClass(node, "text")).map((node) => node.textContent),
          details: nodes.filter((node) => node.localName === "details")
            .map((node) => ({ open: node.hasAttribute("open"), summary: node.childNodes[0]?.textContent })),
          moreToggle: nodes.filter((node) => node.localName === "button" && node.textContent.includes("More detail"))
            .map((node) => node.getAttribute("aria-expanded")),
          tablist: nodes.some((node) => node.getAttribute("role") === "tablist") });
        render(null, root);
      }
      console.log(JSON.stringify(cases));
    """)
    simple, advanced = out
    assert simple["mode"] == "simple" and advanced["mode"] == "advanced"
    assert simple["primary"] == [] and "Refresh" not in simple["text"]
    assert simple["details"] == [] and simple["moreToggle"] == ["false"]   # GUI5-T50: «More detail» is a button with aria-expanded
    assert simple["tablist"] is True   # GUI5-T50: the two pages («Usage», «Jobs at once») are tabs in both modes
    assert advanced["primary"] == ["Refresh"] and advanced["tablist"] is True
    assert "More detail" not in advanced["text"]


@needs_node
@needs_edge
def test_simple_usage_has_no_primary_buttons_in_edge(node_root, tmp_path):
    out = run_node(node_root, DOM_PRELUDE + SERIALIZE + r"""
      const { render, html } = await import("./vendor/htm-preact-standalone.module.js");
      const { SimpleUsage } = await import("./js/usage.js");
      const root = document.createElement("div");
      render(html`<div id="usage"><${SimpleUsage} plans=${{ apps: [] }} refresh=${() => {}} /></div>`, root);
      console.log(JSON.stringify({ markup: root.childNodes.map(toHtml).join("") }));
    """)
    page = tmp_path / "usage.html"
    page.write_text(out["markup"], encoding="utf-8")
    body = f"""
      await resize(1280, 800);
      await load(readFileSync({json.dumps(str(page))}, "utf8"), "#usage");
      cases.push(await evaluate(`(() => [...document.querySelectorAll('#usage button.btn')]
        .filter((node) => !node.classList.contains('secondary') && !node.classList.contains('text')).length)()`));
    """
    assert run_edge(body, tmp_path) == [0]


@needs_node
def test_overlapping_usage_refreshes_ignore_stale_success_and_stale_error(node_root):
    out = run_node(node_root, DOM_PRELUDE + r"""
      const { setCurrentMode } = await import("./js/gui-mode.js");
      const { setLanguage } = await import("./js/i18n.js");
      const { render, html } = await import("./vendor/htm-preact-standalone.module.js");
      const { Usage } = await import("./js/usage.js");
      const ok = (payload) => ({ ok: true, status: 200, json: async () => payload });
      const plansOf = (pct) => ({ generated_at: new Date().toISOString(), apps: [
        { app: "codex", status: "ok", windows: [{ window: "weekly", state: "current", used_percent: pct }] },
      ] });
      const deferred = () => {
        let resolve, reject;
        const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
        return { promise, resolve, reject };
      };
      const queue = [
        () => Promise.resolve(ok(plansOf(10))),
      ];
      globalThis.fetch = async (path) => {
        if (path === "/gui/api/usage/plans") return queue.shift()();
        return ok({});
      };
      setCurrentMode("simple");
      setLanguage("en");
      location._hash = "#usage";
      const root = document.createElement("div");
      render(html`<${Usage} token="fake" />`, root);
      await waitUntil(() => root.textContent.includes("10 % used"), 5000, "initial render");

      const reload = () => allElements(root).find((node) => node.localName === "button" && node.getAttribute("class")?.includes("usage-reload"));
      const d2 = deferred();
      queue.push(() => d2.promise);
      queue.push(() => Promise.resolve(ok(plansOf(80))));
      reload().emit("click");
      reload().emit("click");
      await waitUntil(() => root.textContent.includes("80 % used"), 5000, "newer success");
      d2.resolve(ok(plansOf(15)));
      await new Promise((resolve) => setTimeout(resolve, 40));
      const afterStaleSuccess = {
        text: root.textContent,
        errors: allElements(root).filter((node) => node.getAttribute("role") === "alert").map((node) => node.textContent),
      };

      const d4 = deferred();
      queue.push(() => d4.promise);
      queue.push(() => Promise.resolve(ok(plansOf(92))));
      reload().emit("click");
      reload().emit("click");
      await waitUntil(() => root.textContent.includes("92 % used"), 5000, "second newer success");
      d4.reject(new Error("stale failure"));
      await new Promise((resolve) => setTimeout(resolve, 40));
      const afterStaleError = {
        text: root.textContent,
        errors: allElements(root).filter((node) => node.getAttribute("role") === "alert").map((node) => node.textContent),
      };

      render(null, root);
      console.log(JSON.stringify({ afterStaleSuccess, afterStaleError }));
    """)
    assert "80 % used" in out["afterStaleSuccess"]["text"]
    assert "15 % used" not in out["afterStaleSuccess"]["text"]
    assert out["afterStaleSuccess"]["errors"] == []
    assert "92 % used" in out["afterStaleError"]["text"]
    assert out["afterStaleError"]["errors"] == []


@needs_node
def test_a_superseded_usage_reading_never_leaves_the_page_loading_or_the_button_disabled(node_root):
    """A new token starts a new reading while the first one is still open: only the last one decides what the page shows."""
    out = run_node(node_root, DOM_PRELUDE + r"""
      const { setCurrentMode } = await import("./js/gui-mode.js");
      const { setLanguage } = await import("./js/i18n.js");
      const { render, html } = await import("./vendor/htm-preact-standalone.module.js");
      const { Usage } = await import("./js/usage.js");
      const ok = (payload) => ({ ok: true, status: 200, json: async () => payload });
      const plansOf = (pct) => ({ generated_at: new Date().toISOString(), apps: [
        { app: "codex", status: "ok", windows: [{ window: "weekly", state: "current", used_percent: pct }] },
      ] });
      const open = [];
      globalThis.fetch = (path) => path === "/gui/api/usage/plans"
        ? new Promise((resolve, reject) => { open.push({ resolve, reject }); }) : Promise.resolve(ok({}));
      setCurrentMode("advanced");
      setLanguage("en");
      location._hash = "#usage";
      const root = document.createElement("div");
      const show = (token) => render(html`<${Usage} token=${token} />`, root);
      const pause = () => new Promise((resolve) => setTimeout(resolve, 40));
      const seen = () => {
        const group = allElements(root).find((node) => node.getAttribute("class") === "usage-refresh-control");
        const button = allElements(group).find((node) => node.localName === "button");
        return { text: root.textContent, label: button.textContent, disabled: Boolean(button.disabled) || button.getAttribute("disabled") !== null };
      };
      const { t } = await import("./js/i18n.js");
      const words = { loading: t("usage.loading"), refresh: t("usage.refresh") };

      show("a");
      await waitUntil(() => open.length === 1, 5000, "first reading");
      show("b");
      await waitUntil(() => open.length === 2, 5000, "second reading");
      open[0].resolve(ok(plansOf(15)));
      await pause();
      const oldFirst = seen();                       // the old answer came first: the page still waits for the new one
      open[1].resolve(ok(plansOf(80)));
      await waitUntil(() => root.textContent.includes("80"), 5000, "the new reading");
      await pause();
      const newDone = seen();

      show("c");
      await waitUntil(() => open.length === 3, 5000, "third reading");
      show("d");
      await waitUntil(() => open.length === 4, 5000, "fourth reading");
      open[3].resolve(ok(plansOf(92)));
      await waitUntil(() => root.textContent.includes("92"), 5000, "the last reading");
      await pause();
      const oldNeverAnswered = seen();               // the third one never answers and nobody waits for it
      open[2].reject(new Error("late"));
      await pause();
      const oldFailedLate = seen();
      render(null, root);
      console.log(JSON.stringify({ words, oldFirst, newDone, oldNeverAnswered, oldFailedLate }));
    """)
    words = out["words"]
    assert words["loading"] in out["oldFirst"]["text"] and out["oldFirst"]["disabled"] is True, out["oldFirst"]
    for name in ("newDone", "oldNeverAnswered", "oldFailedLate"):
        seen = out[name]
        assert words["loading"] not in seen["text"] and seen["disabled"] is False and seen["label"] == words["refresh"], (name, seen)
    assert out["oldFailedLate"]["text"] == out["oldNeverAnswered"]["text"]
