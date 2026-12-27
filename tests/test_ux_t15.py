# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T15: compact office actions, list/plan navigation, and phone layout."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from edge_gate import EDGE, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui9_launch import DOM_PRELUDE


NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
OFFICES = STATIC_DIR / "extensions" / "offices"
PLAN = STATIC_DIR / "extensions" / "floor_plan"


def run_node(body: str) -> dict:
    paths = {
        "__VIEW__": OFFICES / "index.js",
        "__PLAN__": PLAN / "index.js",
        "__I18N__": STATIC_DIR / "js" / "i18n.js",
        "__MODE__": STATIC_DIR / "js" / "gui-mode.js",
        "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js",
    }
    for key, path in paths.items():
        body = body.replace(key, json.dumps(path.as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", DOM_PRELUDE + body],
                            capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
def test_empty_list_keeps_import_closed_and_a_loaded_office_has_plan_tabs():
    out = run_node(r"""
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const { setLanguage } = await import(__I18N__);
      const { setCurrentMode } = await import(__MODE__);
      const { render, html } = await import(__PREACT__);
      const { OfficesView } = await import(__VIEW__);
      setLanguage("en"); setCurrentMode("simple");
      let offices = [];
      const office = { id: "a b", name: "Example", state: "ok" };
      const scene = { office, orchestrator: { state: "idle" }, areas: [] };
      const ok = (body) => ({ ok: true, status: 200, json: async () => body });
      globalThis.fetch = async (path) => {
        const url = String(path).split("?")[0];
        if (url === "/gui/api/offices") return ok({ offices });
        if (url.endsWith("/scene")) return ok(scene);
        return ok({ ...office, requirements: { areas: [] } });
      };
      const find = (root, cls) => allElements(root).filter((n) => hasClass(n, cls));
      const root = document.createElement("div");
      render(html`<${OfficesView} token="token" route=${null} />`, root);
      await waitUntil(() => find(root, "offices-empty").length > 0);
      await new Promise((resolve) => setTimeout(resolve, 30));
      const empty = { openedByItself: find(root, "offices-importer").length };          // OFA-T10: the actions are seen first
      find(root, "offices-import-entry")[0].childNodes.find((n) => n.localName === "button").emit("click");
      await waitUntil(() => find(root, "offices-importer").length > 0);
      Object.assign(empty, { importer: find(root, "offices-importer").length,
        primary: allElements(root).filter((n) => n.localName === "button" && hasClass(n, "btn") && !hasClass(n, "secondary")).length });
      allElements(find(root, "offices-importer")[0]).find((n) => n.localName === "button" && n.textContent.trim() === "Cancel").emit("click");
      await waitUntil(() => find(root, "offices-importer").length === 0 && find(root, "offices-empty").length > 0);
      await new Promise((resolve) => setTimeout(resolve, 30));
      empty.closedAfterCancel = find(root, "offices-importer").length === 0;
      find(root, "offices-import-entry")[0].childNodes.find((n) => n.localName === "button").emit("click");
      await waitUntil(() => find(root, "offices-importer").length === 1);
      empty.reopened = true;
      render(null, root);
      offices = [office];
      render(html`<${OfficesView} token="token" route=${null} />`, root);
      await waitUntil(() => find(root, "offices-card").length > 0);
      const withoutPlan = find(root, "floor-plan-tab").length;
      await import(__PLAN__);
      await waitUntil(() => find(root, "floor-plan-tab").length === 2);
      const tabs = find(root, "floor-plan-tab").map((n) => ({ text: n.textContent, href: n.getAttribute("href"),
        current: n.getAttribute("aria-current") }));
      render(null, root);
      offices = [office, { id: "second", name: "Second", state: "ok" }];
      render(html`<${OfficesView} token="token" route=${null} />`, root);
      await waitUntil(() => find(root, "offices-card").length === 2);
      const firstOfMany = find(root, "floor-plan-tab")[1].getAttribute("href");
      console.log(JSON.stringify({ empty, withoutPlan, tabs, firstOfMany }));
      render(null, root);
    """)
    assert out["empty"]["openedByItself"] == 0 and out["empty"]["importer"] == 1
    assert out["empty"]["closedAfterCancel"] and out["empty"]["reopened"]
    assert out["empty"]["primary"] <= 1
    assert out["withoutPlan"] == 0
    assert out["firstOfMany"] == "#floor_plan/a%20b"
    assert out["tabs"] == [
        {"text": "List", "href": "#offices", "current": "page"},
        {"text": "Floor plan", "href": "#floor_plan/a%20b", "current": None},
    ]


@needs_node
def test_actions_are_in_keyboard_menus_in_both_modes():
    out = run_node(r"""
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const { setLanguage } = await import(__I18N__);
      const { setCurrentMode } = await import(__MODE__);
      const { render, html } = await import(__PREACT__);
      const { OfficesView } = await import(__VIEW__);
      setLanguage("en"); setCurrentMode("simple");
      // The focus is wherever the last focus() call put it, as in a browser.
      document.activeElement = null;
      FakeNode.prototype.focus = function () { document.activeElement = this; };
      const office = { id: "example", name: "Example", state: "ok" };
      // «Work» has a team to approve with its link; «Review» has one with no valid link.
      const scene = { office, orchestrator: { state: "idle" }, areas: [
        { id: "work", name: "Work", state: "idle", data_class: "non_sensitive", members: [], degraded: [{ code: "team_not_approved",
          fix: { label: "Approve the team", href: "#new/team/version" } }] },
        { id: "review", name: "Review", state: "idle", data_class: "non_sensitive", members: [], degraded: [{ code: "team_not_approved",
          fix: { label: "Approve the team", href: "" } }] },
      ] };
      const ok = (body) => ({ ok: true, status: 200, json: async () => body });
      globalThis.fetch = async (path) => {
        const url = String(path).split("?")[0];
        if (url === "/gui/api/offices") return ok({ offices: [office] });
        if (url.endsWith("/scene")) return ok(scene);
        return ok({ ...office, requirements: { areas: [] } });
      };
      const find = (root, cls) => allElements(root).filter((n) => hasClass(n, cls));
      const buttons = (node) => allElements(node).filter((n) => n.localName === "button");
      const outsideFold = (node) => { for (let n = node.parentNode; n; n = n.parentNode) if (n.localName === "details") return false; return true; };
      const settles = (predicate) => waitUntil(predicate, 1000).then(() => true, () => false);
      const root = document.createElement("div");
      render(html`<${OfficesView} token="token" route=${null} />`, root);
      await waitUntil(() => find(root, "offices-area").length > 1);
      const officeActions = find(root, "offices-office-actions")[0];
      const area = find(root, "offices-area")[0];
      const simple = { officeButtons: buttons(officeActions).filter((n) => hasClass(n, "btn")).map((n) => n.textContent.trim()),
        approve: allElements(root).filter((n) => n.localName === "a" && n.textContent.trim() === "Review and approve Work").length,
        areaTag: area.localName, areaOpen: area.hasAttribute("open"), ask: allElements(area).some((n) => n.localName === "a" && n.textContent.trim() === "Ask this area") };
      // OFA-T10: one notice for both teams, in sight outside the folded areas, with a link for the team that has an address.
      simple.teamNotices = find(root, "offices-degraded").filter(outsideFold).map((n) => ({ text: n.textContent.trim(),
        links: allElements(n).filter((child) => child.localName === "a").map((child) => child.textContent.trim()) }));
      // A person reaches «⋯» with Tab and presses Enter: the focus is on «⋯» when the menu opens.
      const menuButton = buttons(officeActions).find((n) => n.getAttribute("aria-haspopup") === "menu");
      menuButton.focus();
      menuButton.emit("click");
      await waitUntil(() => find(root, "offices-menu").length > 0);
      simple.items = allElements(find(root, "offices-menu")[0]).filter((n) => n.getAttribute("role") === "menuitem").map((n) => n.textContent.trim());
      simple.focusOnOpen = await settles(() => document.activeElement?.getAttribute?.("role") === "menuitem")
        ? document.activeElement.textContent.trim() : null;
      // Esc goes where the focus is, and bubbles from there as a real key press does.
      document.activeElement.emit("keydown", { key: "Escape", bubbles: true });
      simple.closedOnEscape = await settles(() => find(root, "offices-menu").length === 0);
      simple.focusAfterEscape = document.activeElement === menuButton;
      if (!simple.closedOnEscape) menuButton.emit("click");
      await waitUntil(() => find(root, "offices-menu").length === 0);
      menuButton.emit("click");
      await waitUntil(() => find(root, "offices-menu").length > 0);
      allElements(find(root, "offices-menu")[0]).find((n) => n.textContent.trim() === "Remove" && n.localName === "button").emit("click");
      await waitUntil(() => find(root, "offices-remove-confirm").length > 0);
      simple.confirmation = find(root, "offices-remove-confirm")[0].textContent;
      simple.focusAfterItem = document.activeElement === menuButton;
      const areaMore = buttons(area).find((n) => n.getAttribute("aria-haspopup") === "menu");
      areaMore.emit("click");
      await waitUntil(() => find(area, "offices-menu").length > 0);
      simple.areaItems = allElements(find(area, "offices-menu")[0]).filter((n) => n.getAttribute("role") === "menuitem")
        .map((n) => n.textContent.trim());
      // The area «Remove» asks outside the fold, right after the area, so folding the area does not hide the question.
      allElements(find(area, "offices-menu")[0]).find((n) => n.textContent.trim() === "Remove" && n.localName === "button").emit("click");
      await waitUntil(() => find(root, "offices-remove-confirm").length > 0 && find(area, "offices-menu").length === 0);
      const areaConfirm = find(root, "offices-remove-confirm")[0];
      simple.areaConfirm = { outside: outsideFold(areaConfirm), afterArea: area.nextSibling === areaConfirm,
        text: areaConfirm.textContent };
      render(null, root);
      setCurrentMode("advanced");
      render(html`<${OfficesView} token="token" route=${null} />`, root);
      await waitUntil(() => find(root, "offices-area").length > 0);
      const advanced = { office: buttons(find(root, "offices-office-actions")[0]).filter((n) => hasClass(n, "btn")).map((n) => n.textContent.trim()),
        areaTag: find(root, "offices-area")[0].localName,
        area: buttons(find(root, "offices-area")[0]).filter((n) => hasClass(n, "btn")).map((n) => n.textContent.trim()), menus: [] };
      for (const more of find(root, "offices-more")) {
        more.emit("click");
        await waitUntil(() => find(root, "offices-menu").length > 0);
        advanced.menus.push(allElements(find(root, "offices-menu")[0]).filter((n) => n.getAttribute("role") === "menuitem").map((n) => n.textContent.trim()));
        more.emit("click");
        await waitUntil(() => find(root, "offices-menu").length === 0);
      }
      console.log(JSON.stringify({ simple, advanced }));
      render(null, root);
    """)
    simple, advanced = out["simple"], out["advanced"]
    assert simple["officeButtons"] == ["Add an area", "⋯"]
    assert simple["approve"] == 1
    # UX-T21 / OFA-T10: the notice names every area, then the link text and the help follow the sentence.
    assert len(simple["teamNotices"]) == 1 and simple["teamNotices"][0]["links"] == ["Review and approve Work"]
    assert simple["teamNotices"][0]["text"].startswith("2 teams to approve: Work and ReviewReview and approve Work"), simple["teamNotices"]
    assert simple["areaTag"] == "details" and not simple["areaOpen"] and simple["ask"]
    assert simple["items"] == ["Export office", "Prepare the export with the assistant", "Import again", "Privacy", "Remove"]
    assert simple["focusOnOpen"] == "Export office"
    assert simple["closedOnEscape"] and simple["focusAfterEscape"]
    assert "data is kept" in simple["confirmation"] and simple["focusAfterItem"]
    assert simple["areaItems"] == ["Export area", "Remove"]
    assert simple["areaConfirm"]["outside"] and simple["areaConfirm"]["afterArea"], simple["areaConfirm"]
    assert "data is kept" in simple["areaConfirm"]["text"]
    # OFA-T10: advanced mode folds the areas and keeps every action in the same menus.
    assert advanced["areaTag"] == "details" and advanced["office"] == simple["officeButtons"] and advanced["area"] == ["⋯"]
    assert advanced["menus"] == [simple["areaItems"], simple["areaItems"], simple["items"]]


@needs_edge
def test_office_and_plan_fit_a_390_pixel_viewport(tmp_path):
    def measure(sheet, markup, expression):
        body = f"""
          await resize(390, 800);
          await load({json.dumps(markup)}, ".measure");
          cases.push(await evaluate({json.dumps(expression)}));
        """
        boot = EDGE_BOOT.replace('"--disable-gpu", "--no-first-run",',
                                 '"--disable-gpu", "--no-sandbox", "--no-first-run",')
        result = subprocess.run([NODE, "--input-type=module", "-e", boot + body + EDGE_END,
                                 str(STATIC_DIR / "app.css"), str(sheet), str(EDGE), str(tmp_path / sheet.parent.name)],
                                capture_output=True, text=True, encoding="utf-8", timeout=90, env=os.environ.copy())
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)[0]

    offices = measure(OFFICES / "style.css", '<div class="measure offices-view"><div class="offices-list"><article class="offices-card"><div class="offices-actions offices-office-actions"><button class="btn secondary">Add an area</button><div class="offices-menu-wrap"><button class="btn secondary offices-more">⋯</button><div class="offices-menu" role="menu"><button type="button" role="menuitem">Privacy</button></div></div></div><details class="offices-row offices-area"><summary>Work and status</summary></details></article></div></div>',
                      '({overflow: document.documentElement.scrollWidth > innerWidth, primary: document.querySelectorAll(".offices-view .btn:not(.secondary)").length, item: document.querySelector(".offices-menu button").getBoundingClientRect().height})')
    plan = measure(PLAN / "style.css", '<div class="measure floor-plan-view"><div class="floor-plan-canvas"><div class="floor-plan-tools"><button class="floor-plan-zoom">+</button><button class="floor-plan-zoom">−</button><button class="floor-plan-zoom">Fit all</button></div><svg class="floor-plan-svg"><text class="floor-plan-node-title">Position</text><text class="floor-plan-node-state">Working</text></svg></div></div>',
                   '({overflow: document.documentElement.scrollWidth > innerWidth, tools: document.querySelector(".floor-plan-tools").scrollWidth <= document.querySelector(".floor-plan-canvas").clientWidth, title: parseFloat(getComputedStyle(document.querySelector(".floor-plan-node-title")).fontSize), state: parseFloat(getComputedStyle(document.querySelector(".floor-plan-node-state")).fontSize)})')
    assert not offices["overflow"] and offices["primary"] <= 1
    assert offices["item"] >= 44, offices  # each «⋯» entry is a 44 px target, as every other control
    assert not plan["overflow"] and plan["tools"] and plan["title"] >= 12 and plan["state"] >= 12
