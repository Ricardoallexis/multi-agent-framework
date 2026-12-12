# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T50: «Usage» and «Jobs at once» are two tabs of one page; each app is one card with its windows and dated resets."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from edge_gate import needs_edge
from tests.test_gui5_t16 import run_edge
from tests.test_gui9_launch import DOM_PRELUDE

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
CONCURRENCY = STATIC_DIR / "extensions" / "concurrency"

CONFIG = {
    "mode": "normal", "margin": 10, "margins": {"eco": 30, "normal": 10, "performance": 3, "maximum": 3}, "manual": 256,
    "per_app": {}, "per_model": {}, "allow_t4": False, "duration": None, "expires_at": None, "selection": "auto",
    "limit": 2, "reason": "x", "code": "quota_window", "app": "codex", "window": "five_hour", "mode_reason": "saved_setting",
}


@pytest.fixture(scope="module")
def node_root(tmp_path_factory):
    root = tmp_path_factory.mktemp("gui5-t50-static")
    for name in ("js", "i18n", "vendor", "extensions"):
        shutil.copytree(STATIC_DIR / name, root / name)
    (root / "package.json").write_text('{"type":"module"}', encoding="utf-8")
    return root


def run_node(root, body):
    script = root / "usage-t50.mjs"
    script.write_text(body, encoding="utf-8")
    result = subprocess.run([NODE, str(script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


# Real render in the fake DOM of the prelude: the page, its tabs and the concurrency card.
PAGE = DOM_PRELUDE + r"""
const { setCurrentMode } = await import("./js/gui-mode.js");
const { setLanguage } = await import("./js/i18n.js");
const { render, html } = await import("./vendor/htm-preact-standalone.module.js");
await import("./extensions/concurrency/index.js");
const { Usage } = await import("./js/usage.js");
location.replace = (href) => { location.replaced = (location.replaced || 0) + 1; location.hash = href; };
const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
const endOfToday = () => { const d = new Date(); d.setHours(23, 59, 0, 0); return d.toISOString(); };   // today whatever the clock says
const inHours = (hours) => new Date(Date.now() + hours * 3600000).toISOString();
const plans = () => ({ generated_at: new Date().toISOString(), apps: [
  { app: "codex", status: "ok", windows: [
    { window: "five_hour", state: "current", used_percent: 62, resets_at: endOfToday() },
    { window: "weekly", state: "current", used_percent: 20, resets_at: inHours(24 * 20) }] },
  { app: "copilot", status: "ok", credits: { used: 100, cap: 300 }, windows: [
    { window: "monthly", state: "current", used_percent: 42.7, resets_at: inHours(24 * 20) }] },
] });
let current = plans();
globalThis.fetch = async (path) => reply(path === "/gui/api/usage/plans" ? current
  : path === "/gui/api/settings/concurrency" ? __CONFIG__ : {});
const tabsOf = (root) => allElements(root).filter((node) => node.getAttribute("role") === "tab");
const mount = async (mode, language, hash) => {
  setLanguage(language); setCurrentMode(mode); location._hash = hash;
  const root = document.createElement("div");
  render(html`<${Usage} token="fake" />`, root);
  await waitUntil(() => root.textContent.includes("Codex") || hash.includes("at-once"), 5000, "the page");
  return root;
};
""".replace("__CONFIG__", json.dumps(CONFIG))


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_two_tabs_follow_the_address_and_back_returns_to_usage(node_root, mode):
    out = run_node(node_root, PAGE + r"""
      const mode = __MODE__;
      const result = {};
      const root = await mount(mode, "en", "#usage");
      const page = () => tabsOf(root).filter((node) => ["Usage", "Jobs at once"].includes(node.textContent));
      result.labels = page().map((node) => node.textContent);
      result.selected = page().map((node) => node.getAttribute("aria-selected"));
      result.tabindex = page().map((node) => node.getAttribute("tabindex"));
      result.usageText = root.textContent;
      page()[1].emit("click");
      result.hashAfterClick = location.hash;
      await waitUntil(() => root.textContent.includes("Nothing changes until you press Save"), 5000, "the concurrency card");
      result.selectedAtOnce = page().map((node) => node.getAttribute("aria-selected"));
      result.atOnceText = root.textContent;
      result.links = allElements(root).filter((node) => node.localName === "a").map((node) => node.getAttribute("href"));
      location.hash = "#usage";   // what the Back button does
      await waitUntil(() => root.textContent.includes("Codex"), 5000, "Back to usage");
      result.selectedBack = page().map((node) => node.getAttribute("aria-selected"));
      render(null, root);
      const direct = await mount(mode, "es", "#usage/at-once");
      await waitUntil(() => direct.textContent.includes("Nada cambia hasta"), 5000, "the card from the address");
      result.directLabels = tabsOf(direct).map((node) => node.textContent).filter((text) => ["Uso", "Tareas a la vez"].includes(text));
      result.directSelected = tabsOf(direct).filter((node) => ["Uso", "Tareas a la vez"].includes(node.textContent))
        .map((node) => node.getAttribute("aria-selected"));
      render(null, direct);
      console.log(JSON.stringify(result));
    """.replace("__MODE__", json.dumps(mode)))
    assert out["labels"] == ["Usage", "Jobs at once"]
    assert out["selected"] == ["true", "false"] and out["tabindex"] == ["0", "-1"]
    assert out["hashAfterClick"] == "#usage/at-once"
    assert out["selectedAtOnce"] == ["false", "true"]
    assert out["selectedBack"] == ["true", "false"]
    assert out["directLabels"] == ["Uso", "Tareas a la vez"] and out["directSelected"] == ["false", "true"]
    for text in (out["usageText"], out["atOnceText"]):
        assert "Work at the same time" not in text and "Open Work at the same time" not in text
    assert "#concurrency" not in out["links"]


@needs_node
def test_each_app_is_one_card_with_its_windows_and_dated_resets(node_root):
    out = run_node(node_root, PAGE + r"""
      const root = await mount("simple", "en", "#usage");
      const cards = allElements(root).filter((node) => node.getAttribute("class")?.split(" ").includes("usage-app-card"))
        .map((card) => ({ title: allElements(card).filter((node) => node.localName === "h4").map((node) => node.textContent),
          text: card.textContent,
          bars: allElements(card).filter((node) => node.getAttribute("role") === "progressbar").length }));
      const date = new Intl.DateTimeFormat("en", { day: "numeric", month: "short" }).format(new Date(Date.now() + 20 * 86400000));
      console.log(JSON.stringify({ cards, date }));
    """)
    cards = {card["title"][0]: card for card in out["cards"]}
    assert sorted(cards) == ["Codex", "Copilot"] and all(len(card["title"]) == 1 for card in cards.values())
    assert cards["Codex"]["bars"] == 2 and cards["Copilot"]["bars"] == 1
    codex = cards["Codex"]["text"]
    assert "Five hours" in codex and "Week" in codex and "62" in codex
    assert "Renews today at" in codex                                  # a reset of today says no date
    assert f"Renews {out['date']} at" in codex                         # any other day says its date
    assert "Month" in cards["Copilot"]["text"] and f"Renews {out['date']} at" in cards["Copilot"]["text"]
    assert "Codex · " not in codex                                     # the name is no longer repeated in each bar title


@needs_node
def test_summary_names_only_the_closest_window_and_hides_under_fifty(node_root):
    out = run_node(node_root, PAGE + r"""
      const summary = (root) => allElements(root).filter((node) => node.getAttribute("class")?.split(" ").includes("usage-nearest"))
        .map((node) => node.textContent);
      const result = {};
      const root = await mount("simple", "en", "#usage");
      result.over = summary(root);
      const es = await mount("simple", "es", "#usage");
      result.overEs = summary(es);
      render(null, root); render(null, es);
      current = plans();
      current.apps[0].windows[0].used_percent = 40;
      current.apps[0].windows[1].used_percent = 20;
      const low = await mount("simple", "en", "#usage");
      result.under = summary(low);
      result.lowText = low.textContent;
      render(null, low);
      console.log(JSON.stringify(result));
    """)
    assert len(out["over"]) == 1 and out["over"][0].startswith("Closest to the limit: Codex")
    assert "62" in out["over"][0] and "Copilot" not in out["over"][0] and "Renews" in out["over"][0]
    assert len(out["overEs"]) == 1 and out["overEs"][0].startswith("Más cerca del límite: Codex")
    assert out["under"] == []                                          # 42.7 % is the highest and does not pass 50 %
    assert "Closest to the limit" not in out["lowText"]


@needs_node
def test_more_detail_is_a_disclosure_button_with_aria_expanded(node_root):
    out = run_node(node_root, PAGE + r"""
      const root = await mount("simple", "en", "#usage");
      const toggle = () => allElements(root).find((node) => node.localName === "button" && node.textContent.includes("More detail"));
      const first = toggle();
      const result = { tag: first.localName, closed: first.getAttribute("aria-expanded"), text: first.textContent,
        controls: first.getAttribute("aria-controls"), described: first.getAttribute("aria-describedby"),
        summaryFold: allElements(root).filter((node) => node.localName === "summary").map((node) => node.textContent) };
      first.emit("click");
      await waitUntil(() => toggle().getAttribute("aria-expanded") === "true", 5000, "the open state");
      result.open = toggle().getAttribute("aria-expanded");
      result.openText = toggle().textContent;
      result.bodyHidden = allElements(root).find((node) => node.id === result.controls)?.hidden;
      toggle().emit("click");
      await waitUntil(() => toggle().getAttribute("aria-expanded") === "false", 5000, "closed again");
      render(null, root);
      console.log(JSON.stringify(result));
    """)
    assert out["tag"] == "button" and out["closed"] == "false" and out["open"] == "true"
    assert out["text"].startswith("▸") and out["openText"].startswith("▾")
    assert out["controls"] and out["described"] and out["bodyHidden"] is False
    assert "More detail" not in out["summaryFold"] and not any("Work at" in text for text in out["summaryFold"])


def read(path):
    return path.read_text(encoding="utf-8")


def test_one_name_for_the_second_tab_in_both_languages_and_both_files():
    en = read(CONCURRENCY / "i18n.js")
    assert '"ext.concurrency.view": "Jobs at once"' in en and '"ext.concurrency.link": "Jobs at once"' in en
    assert '"ext.concurrency.view": "Tareas a la vez"' in en and '"ext.concurrency.link": "Tareas a la vez"' in en
    help_en = read(CONCURRENCY / "help.js")
    assert '"title": "Jobs at once"' in help_en.split('"concurrency.refresh"')[0]
    assert 'title: "Tareas a la vez"' in en.split('"help.concurrency.refresh"')[0]
    usage_en = read(STATIC_DIR / "i18n" / "en" / "usage.js")
    usage_es = read(STATIC_DIR / "i18n" / "es" / "usage.js")
    assert '"usage.tab_at_once": "Jobs at once"' in usage_en and '"usage.tab_at_once": "Tareas a la vez"' in usage_es
    for old in ("usage.concurrency_fold", "usage.concurrency_open", "usage.concurrency_explain"):
        assert old not in usage_en and old not in usage_es
    for text in (en, help_en, usage_en, usage_es, read(STATIC_DIR / "js" / "usage.js")):
        assert "Work at once" not in text and "Work at the same time" not in text and "Trabajo a la vez" not in text


def test_new_usage_keys_have_english_and_spanish_and_no_unsafe_markup():
    keys = lambda text: set(re.findall(r'^\s*"(usage\.[a-z_.]+)":', text, re.M))   # noqa: E731
    en = keys(read(STATIC_DIR / "i18n" / "en" / "usage.js"))
    es = keys(read(STATIC_DIR / "i18n" / "es" / "usage.js"))
    assert en == es
    for key in ("usage.tab_usage", "usage.tab_at_once", "usage.pages", "usage.nearest", "usage.nearest_today", "usage.nearest_no_reset",
                "usage.renews_today", "usage.renews_dated"):
        assert key in en, key
    for path in (STATIC_DIR / "js" / "usage.js", *CONCURRENCY.glob("*.js")):
        source = read(path)
        assert "innerHTML" not in source and "style=" not in source and "dangerouslySetInnerHTML" not in source, path.name


@needs_node
@needs_edge
@pytest.mark.parametrize("language", ["en", "es"])
def test_usage_page_tabs_and_cards_fit_390_px_in_edge(node_root, tmp_path, language):
    out = run_node(node_root, PAGE + r"""
      const VOID = new Set(["input", "br", "img", "meta", "hr"]);
      const esc = (value) => String(value).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
      const toHtml = (node) => {
        if (node.nodeType === 3) return esc(node.data).replace(/&quot;/g, '"');
        if (node.nodeType !== 1) return "";
        const attrs = new Map(node._attributes);
        if (node.id) attrs.set("id", node.id);
        if (node.type) attrs.set("type", node.type);
        if (node.hidden) attrs.set("hidden", "");
        if (node.disabled) attrs.set("disabled", "");
        if (node.checked) attrs.set("checked", "");
        if (["input", "option"].includes(node.localName) && node.value !== "" && node.value != null) attrs.set("value", node.value);
        const open = "<" + node.localName + [...attrs].map(([name, value]) => " " + name + '="' + esc(value) + '"').join("") + ">";
        return VOID.has(node.localName) ? open : open + node.childNodes.map(toHtml).join("") + "</" + node.localName + ">";
      };
      const markup = {};
      const first = await mount("simple", __LANGUAGE__, "#usage");
      markup.usage = toHtml(first);
      render(null, first);
      const second = await mount("simple", __LANGUAGE__, "#usage/at-once");
      await waitUntil(() => second.textContent.includes(__LANGUAGE__ === "es" ? "Nada cambia hasta" : "Nothing changes until"), 5000, "the card");
      markup.atOnce = toHtml(second);
      render(null, second);
      console.log(JSON.stringify({ markup }));
    """.replace("__LANGUAGE__", json.dumps(language)))
    css = (CONCURRENCY / "style.css").read_text(encoding="utf-8")
    for name, markup in out["markup"].items():
        (tmp_path / (name + ".html")).write_text("<style>" + css + "</style>" + markup, encoding="utf-8")
    body = f"""
      await resize(390, 844);
      for (const name of ["usage", "atOnce"]) {{
        await load('<main class="content">' + readFileSync({json.dumps(str(tmp_path))} + "/" + name + ".html", "utf8") + '</main>', ".usage-view");
        cases.push(await evaluate(`(() => {{
          const tabs = [...document.querySelectorAll('[role=tab]')];
          const targets = [...document.querySelectorAll('.usage-view button, .usage-view a, .usage-view select, .usage-view input:not([type=checkbox])')]
            .filter((node) => node.getBoundingClientRect().width > 0 && !node.closest('.help-block'));
          const overflow = [...document.querySelectorAll('.usage-view *')].filter((node) => node.getBoundingClientRect().right > innerWidth + 0.5).length;
          return {{ tabs: tabs.length, minHeight: Math.min(...tabs.map((node) => node.getBoundingClientRect().height)),
            small: targets.filter((node) => node.getBoundingClientRect().height < 43.5 && !node.classList.contains('help-toggle')).length,
            scroll: document.documentElement.scrollWidth - innerWidth, overflow,
            cards: document.querySelectorAll('.usage-app-card').length,
            concurrency: document.querySelectorAll('.concurrency-view').length }};
        }})()`));
      }}
    """
    first, second = run_edge(body, tmp_path)
    assert first["tabs"] == 2 and first["minHeight"] >= 44 and first["cards"] == 2 and first["concurrency"] == 0
    assert second["tabs"] == 2 and second["minHeight"] >= 44 and second["concurrency"] == 1
    for result in (first, second):
        assert result["scroll"] <= 0 and result["overflow"] == 0, result
    assert second["small"] == 0, second


@needs_node
def test_the_old_concurrency_address_is_replaced_by_the_second_tab(node_root):
    out = run_node(node_root, PAGE + r"""
      const root = await mount("simple", "en", "#concurrency");
      const { ConcurrencyView } = await import("./extensions/concurrency/index.js");
      const card = document.createElement("div");
      location.replaced = 0; location._hash = "#concurrency";
      render(html`<${ConcurrencyView} token="fake" />`, card);
      await waitUntil(() => location.replaced === 1, 5000, "the redirect");
      const result = { hash: location.hash, replaced: location.replaced };
      render(null, card);
      location._hash = "#usage/at-once"; location.replaced = 0;
      render(html`<${ConcurrencyView} token="fake" />`, card);
      await new Promise((resolve) => setTimeout(resolve, 100));
      result.insideTab = { hash: location.hash, replaced: location.replaced };
      render(null, card); render(null, root);
      console.log(JSON.stringify(result));
    """)
    assert out["hash"] == "#usage/at-once" and out["replaced"] == 1       # replace, not a new history entry
    assert out["insideTab"] == {"hash": "#usage/at-once", "replaced": 0}   # inside the tab it does nothing


def test_the_page_tabs_pass_their_help():
    source = read(STATIC_DIR / "js" / "usage.js")
    assert re.search(r'<\$\{Tabs\} id="usagepage"[^\n]*helpFor\("usage\.section"\)', source)
