# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""VOF-T03: office routes, scoped workflows, privacy choices and plan fallback in «Nueva sesión»."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from tests.gui_text import ui_text
from tests.test_gui9_launch import DOM_PRELUDE
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@needs_node
def test_single_office_area_route_keeps_project_only_plus_menu_keyboard_reachable():
    script = DOM_PRELUDE + r"""
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { setLanguage } = await import(__I18N__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      setLanguage("en");
      setCurrentMode("simple");
      location._hash = "#new/office/bakery/front";
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      globalThis.fetch = async (path) => {
        if (path === "/gui/api/offices") return reply({ offices: [{ id: "bakery", name: "Bakery" }] });
        if (path === "/gui/api/offices/bakery") return reply({ id: "bakery", name: "Bakery", areas: [{ id: "front", name: "Front" }] });
        if (path === "/gui/api/offices/bakery/scene") return reply({ office: { id: "bakery" }, areas: [{ data_class: "non_sensitive" }] });
        if (path === "/gui/api/offices/bakery/privacy") return reply({ areas: [{ id: "front", data_class: "non_sensitive", cloud_effective: true }] });
        if (path === "/gui/api/connections") return reply({ connections: [] });
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
        if (path.startsWith("/gui/api/runs")) return reply([{ id: "r1", project_name: "Alpha", status: "completed" }]);
        throw new Error("Unexpected fake API request: " + path);
      };
      const root = document.createElement("div");
      render(html`<${NewSession} token="fake" mock=${true} />`, root);
      await waitUntil(() => allElements(root).find((node) => hasClass(node, "ns-where"))?.textContent.includes("Front"), 5000, "area route");
      const mode = allElements(root).some((node) => node.id === "ns-mode-select") ? "select" : "none";   // UX-T07: simple mode has no mode select
      const plus = allElements(root).find((node) => hasClass(node, "ns-plus"));
      await waitUntil(() => plus.parentNode.hidden === false, 5000, "project only plus");
      plus.emit("click", { target: plus });
      await waitUntil(() => Boolean(allElements(root).find((node) => node.id === "ns-project-select")), 5000, "project in menu");
      const inMenu = allElements(allElements(root).find((node) => hasClass(node, "ns-plus-menu")));
      const select = inMenu.find((node) => node.id === "ns-project-select");
      const office = inMenu.find((node) => node.id === "ns-office-select")?.value;   // OFA-T17: the office is chosen in «+»
      let focused = 0;
      plus.focus = () => { focused += 1; };
      const wrap = plus.parentNode;
      const escape = select.emit("keydown", { key: "Escape", bubbles: true });
      await waitUntil(() => !allElements(root).some((node) => hasClass(node, "ns-plus-menu")), 5000, "menu closed");
      console.log(JSON.stringify({ mode, office, route: location.hash, menu: Boolean(select), hidden: wrap.hidden,
        escape: escape.defaultPrevented, focused }));
      render(null, root);
    """.replace("__GUI_MODE__", file_url(JS / "gui-mode.js")) \
        .replace("__I18N__", file_url(JS / "i18n.js")) \
        .replace("__PREACT__", file_url(STATIC_DIR / "vendor" / "htm-preact-standalone.module.js")) \
        .replace("__NEW_SESSION__", file_url(JS / "new-session.js"))
    assert run_node(script) == {"mode": "none", "office": "bakery", "route": "#new/office/bakery/front",
                                "menu": True, "hidden": False, "escape": True, "focused": 1}


@needs_node
def test_privacy_rows_hide_unnamed_area_ids_in_simple_mode():
    out = run_node("""
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { privacyRows } = await import(__LEVEL__);
      const payload = { areas: [{ id: "internal-area-id", cloud: { source: "default" } }] };
      const areas = [{ id: "internal-area-id", name: "" }];
      setCurrentMode("simple");
      const simple = privacyRows(payload, areas)[0].name;
      setCurrentMode("advanced");
      const advanced = privacyRows(payload, areas)[0].name;
      console.log(JSON.stringify({ simple, advanced }));
    """.replace("__GUI_MODE__", file_url(JS / "gui-mode.js"))
        .replace("__LEVEL__", file_url(JS / "office-level-question.js")))
    assert "internal-area-id" not in out["simple"]
    assert out["advanced"] == "internal-area-id"


@needs_node
def test_plus_menu_closes_when_office_route_has_no_available_entries():
    script = DOM_PRELUDE + r"""
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      setCurrentMode("simple");
      location._hash = "#new";
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      globalThis.fetch = async (path) => {
        if (path === "/gui/api/offices") return reply({ offices: [{ id: "bakery", name: "Bakery" }] });
        if (path === "/gui/api/offices/bakery") return reply({ id: "bakery", name: "Bakery", areas: [{ id: "front", name: "Front" }] });
        if (path === "/gui/api/offices/bakery/scene") return reply({ office: { id: "bakery" }, areas: [{ data_class: "non_sensitive" }] });
        if (path === "/gui/api/offices/bakery/privacy") return reply({ areas: [{ id: "front", data_class: "non_sensitive", cloud_effective: true }] });
        if (path === "/gui/api/bundles") return reply([{ name: "general" }]);
        if (path === "/gui/api/connections") return reply({ connections: [] });
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
        if (path.startsWith("/gui/api/runs")) return reply([]);
        throw new Error("Unexpected fake API request: " + path);
      };
      const root = document.createElement("div");
      render(html`<${NewSession} token="fake" mock=${true} />`, root);
      await waitUntil(() => Boolean(allElements(root).find((node) => hasClass(node, "ns-plus"))), 5000, "plus button");
      const plus = allElements(root).find((node) => hasClass(node, "ns-plus"));
      plus.emit("click", { target: plus });
      await waitUntil(() => allElements(root).some((node) => hasClass(node, "ns-plus-menu")), 5000, "open menu");
      await waitUntil(() => (windowListeners.get("hashchange")?.size || 0) > 0, 5000, "route listener");
      location.hash = "#new/office/bakery/front";
      const currentPlus = () => allElements(root).find((node) => hasClass(node, "ns-plus"));
      await waitUntil(() => allElements(root).some((node) => hasClass(node, "ns-office-chat"))
        && currentPlus()?.getAttribute("aria-expanded") === "false" && !allElements(root).some((node) => hasClass(node, "ns-plus-menu")),
        5000, "the office with a closed menu");
      console.log(JSON.stringify({ hidden: currentPlus()?.parentNode.hidden, expanded: currentPlus()?.getAttribute("aria-expanded"),
        menu: allElements(root).some((node) => hasClass(node, "ns-plus-menu")), route: location.hash,
        mode: allElements(root).some((node) => node.id === "ns-mode-select") ? "select" : "none" }));
      render(null, root);
    """.replace("__GUI_MODE__", file_url(JS / "gui-mode.js")) \
        .replace("__PREACT__", file_url(STATIC_DIR / "vendor" / "htm-preact-standalone.module.js")) \
        .replace("__NEW_SESSION__", file_url(JS / "new-session.js"))
    # OFA-T17: «+» stays, because the office is chosen there.
    assert run_node(script) == {"hidden": False, "expanded": "false", "menu": False,
                                "route": "#new/office/bakery/front", "mode": "none"}


@needs_node
def test_plus_menu_closes_on_hash_changes_while_entries_remain_available():
    script = DOM_PRELUDE + r"""
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      setCurrentMode("advanced");   // UX-T09: in simple mode the starters left «＋», so the menu would have no entries to keep available
      location._hash = "#new";
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      globalThis.fetch = async (path) => {
        if (path === "/gui/api/offices") return reply({ offices: [{ id: "bakery", name: "Bakery" }] });
        if (path === "/gui/api/offices/bakery") return reply({ id: "bakery", name: "Bakery", areas: [{ id: "front", name: "Front" }] });
        if (path === "/gui/api/offices/bakery/scene") return reply({ office: { id: "bakery" }, areas: [{ data_class: "non_sensitive" }] });
        if (path === "/gui/api/offices/bakery/privacy") return reply({ areas: [{ id: "front", data_class: "non_sensitive", cloud_effective: true }] });
        if (path === "/gui/api/connections") return reply({ connections: [] });
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
        if (path.startsWith("/gui/api/runs")) return reply([]);
        throw new Error("Unexpected fake API request: " + path);
      };
      const root = document.createElement("div");
      render(html`<${NewSession} token="fake" mock=${true} />`, root);
      const plus = () => allElements(root).find((node) => hasClass(node, "ns-plus"));
      const menu = () => allElements(root).some((node) => hasClass(node, "ns-plus-menu"));
      await waitUntil(() => plus() && (windowListeners.get("hashchange")?.size || 0) > 0, 5000, "route listener");
      plus().emit("click", { target: plus() });
      await waitUntil(menu, 5000, "initial menu");
      location.hash = "#new/office/bakery";
      await waitUntil(() => plus()?.parentNode.hidden === false && !menu() && plus()?.getAttribute("aria-expanded") === "false", 5000, "office menu closed");
      plus().emit("click", { target: plus() });
      await waitUntil(menu, 5000, "office menu reopened");
      location.hash = "#new";
      await waitUntil(() => plus()?.parentNode.hidden === false && !menu() && plus()?.getAttribute("aria-expanded") === "false", 5000, "home menu closed");
      console.log(JSON.stringify({ route: location.hash, menu: menu(), available: !plus().parentNode.hidden }));
      render(null, root);
    """.replace("__GUI_MODE__", file_url(JS / "gui-mode.js")) \
        .replace("__PREACT__", file_url(STATIC_DIR / "vendor" / "htm-preact-standalone.module.js")) \
        .replace("__NEW_SESSION__", file_url(JS / "new-session.js"))
    assert run_node(script) == {"route": "#new", "menu": False, "available": True}


@needs_node
def test_office_workflows_are_discreet_in_simple_and_selectable_without_advanced_mode():
    script = DOM_PRELUDE + r"""
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { setLanguage, t } = await import(__I18N__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      setLanguage("en");
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      const runScene = async (mode, route, selection) => {
        setCurrentMode(mode);
        location._hash = route;
        const requested = [];
        let workflowCalls = 0;
        globalThis.fetch = async (path) => {
          if (path === "/gui/api/offices") return reply({ offices: [{ id: "cafe_internal_id", name: "Cafe" }] });
          if (path === "/gui/api/offices/cafe_internal_id") return reply({ id: "cafe_internal_id", name: "Cafe",
            areas: [{ id: "menu_internal_id", name: "Menu" }, { id: "notices_internal_id", name: "Notices" }] });
          if (path === "/gui/api/offices/cafe_internal_id/scene") return reply({ office: { id: "cafe_internal_id" }, areas: [{ data_class: "non_sensitive" }] });
          if (path === "/gui/api/offices/cafe_internal_id/privacy") return reply({ areas: [
            { id: "menu_internal_id", data_class: "non_sensitive", cloud_effective: true },
            { id: "notices_internal_id", data_class: "non_sensitive", cloud_effective: true }] });
          if (path.includes("/inputs")) { requested.push(path); return reply({ description: "Ready", inputs: [] }); }
          if (path.startsWith("/gui/api/workflows")) workflowCalls += 1;
          if (path.startsWith("/gui/api/workflows")) return reply(selection === "empty" ? [] : path.includes("notices_internal_id")
            ? [{ id: "write_notice", bundle: "cafe_internal_id__notices_internal_id", label: "Write a notice" }]
            : [{ id: "weekly_menu", bundle: "cafe_internal_id__menu_internal_id", label: "Weekly menu" }]);
          if (path === "/gui/api/connections") return reply({ connections: [] });
          if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
          if (path === "/gui/api/runs/preview") return reply({ routing: { steps: [], catalog_models: [] }, steps: [], missing_inputs: [], empty_optional_inputs: [] });
          if (path.startsWith("/gui/api/runs")) return reply([]);
          throw new Error("Unexpected fake API request: " + path);
        };
        const root = document.createElement("div");
        render(html`<${NewSession} token="fake" mock=${true} />`, root);
        if (selection === "empty") {
          // An office with no workflows: once its options are counted, no toggle opens an empty list.
          const counted = t("new_session.office_option_many", { count: 0 });
          await waitUntil(() => workflowCalls > 0
            && allElements(root).some((node) => node.getAttribute?.("role") === "status" && node.textContent === counted),
            5000, "empty office catalog");
          const plus = allElements(root).find((node) => hasClass(node, "ns-plus"));
          plus.emit("click", { target: plus });
          await waitUntil(() => allElements(root).some((node) => hasClass(node, "ns-plus-menu")), 5000, "the menu of an empty office");
          const result = { toggle: allElements(root).some((node) => hasClass(node, "ns-office-workflows-toggle")),
            picker: allElements(root).some((node) => hasClass(node, "ns-office-areas")),
            strayHelp: allElements(root).some((node) => node.id === "help-chat-office-office-areas-hint") };
          render(null, root);
          return result;
        }
        const picker = () => allElements(root).find((node) => hasClass(node, "ns-office-areas"));
        await waitUntil(() => Boolean(picker()), 5000, "the areas of the office");
        const toggle = () => allElements(root).find((node) => hasClass(node, "ns-office-workflows-toggle"));
        const privacy = () => allElements(root).some((node) => node.textContent?.includes("Highest privacy level:"));
        if (mode === "advanced") await waitUntil(privacy, 5000, "the privacy level");
        const initiallyVisible = Boolean(picker());
        const openMenu = async () => {      // OFA-T17: the entry that folds and unfolds the list lives in «+»
          const plus = allElements(root).find((node) => hasClass(node, "ns-plus"));
          plus.emit("click", { target: plus });
          await waitUntil(() => Boolean(toggle()), 5000, "the entry of the areas");
        };
        await openMenu();
        const privacyInitiallyVisible = privacy();
        const toggleLabel = toggle()?.textContent;
        const toggleFromOwnKey = toggle() ? toggleLabel === t("new_session.office_workflows_toggle") : null;
        const keyboardButton = toggle()?.localName === "button" && (toggle()?.type === "button" || toggle()?.getAttribute("type") === "button")
          && toggle()?.getAttribute("aria-expanded") === "true" && Boolean(toggle()?.getAttribute("aria-describedby"));
        const controlsPicker = Boolean(picker().id) && toggle().getAttribute("aria-controls") === picker().id;
        const activateByKey = (button, key) => {
          button.focus();
          const event = button.emit("keydown", { key });
          if (!event.defaultPrevented && button.localName === "button" && !button.disabled) button.emit("click");
          return !event.defaultPrevented;
        };
        let keyboardActivation = false;
        const press = () => { if (selection === "Notices") keyboardActivation = activateByKey(toggle(), "Enter"); else toggle().emit("click", { target: toggle() }); };
        press();
        await waitUntil(() => !picker(), 5000, "folded list of areas");
        await openMenu();
        const foldedSaysSo = toggle().getAttribute("aria-expanded") === "false";
        press();
        await waitUntil(() => Boolean(picker()), 5000, "opened list of areas");
        const labels = allElements(picker()).filter((node) => hasClass(node, "ns-area-name")).map((node) => node.textContent);
        const leakedIds = /cafe_internal_id|menu_internal_id|notices_internal_id/.test(picker().textContent);
        let openAfterRoute = null;
        if (selection === "reroute") {
          await openMenu();
          press();
          await waitUntil(() => !picker(), 5000, "folded before leaving");
          location.hash = "#new";
          await waitUntil(() => !allElements(root).some((node) => hasClass(node, "ns-office-chat")), 5000, "left the office route");
          location.hash = route;
          await waitUntil(() => Boolean(picker()), 5000, "back on the office route");
          openAfterRoute = true;
        }
        const whereText = () => allElements(root).find((node) => hasClass(node, "ns-where"))?.textContent || "";
        const onArea = route.split("/").length > 3;
        if (onArea) await waitUntil(() => whereText().includes("(Normal)"), 5000, "area privacy level in where");
        const previousRequests = requested.length;
        let choosingRequests = null;
        if (selection && selection !== "reroute") {
          const card = allElements(picker()).find((node) => hasClass(node, "ns-area")
            && allElements(node).some((item) => hasClass(item, "ns-area-name") && item.textContent === selection));
          if (selection === "Notices") keyboardActivation = activateByKey(card, " ") && keyboardActivation;
          else card.emit("click", { target: card });
          await waitUntil(() => allElements(root).some((node) => hasClass(node, "ns-area-tag-name") && node.textContent === selection), 5000, "the chosen area");
          choosingRequests = requested.length - previousRequests;      // touching an area only chooses it; the text sent opens it
          const box = allElements(root).find((node) => node.id === "ns-composer-input");
          box.value = "Something for Monday";
          box.emit("input", { target: box, currentTarget: box });
          await waitUntil(() => !allElements(root).find((node) => hasClass(node, "ns-send")).disabled, 5000, "the box is ready");
          const form = allElements(root).find((node) => hasClass(node, "ns-composer"));
          form.emit("submit", { target: form });
          await waitUntil(() => requested.length > previousRequests, 5000, "selected workflow");
        }
        const result = { initiallyVisible, privacyInitiallyVisible, toggleLabel, toggleFromOwnKey, controlsPicker, keyboardButton,
          keyboardActivation, labels, leakedIds, foldedSaysSo, openAfterRoute, choosingRequests, where: onArea ? whereText() : null,
          selected: requested.length > previousRequests };
        render(null, root);
        return result;
      };
      const english = {
        first: await runScene("simple", "#new/office/cafe_internal_id", "Menu"),
        second: await runScene("simple", "#new/office/cafe_internal_id", "Notices"),
        advanced: await runScene("advanced", "#new/office/cafe_internal_id", ""),
        area: await runScene("simple", "#new/office/cafe_internal_id/menu_internal_id", ""),
        reroute: await runScene("simple", "#new/office/cafe_internal_id", "reroute"),
        empty: await runScene("simple", "#new/office/cafe_internal_id", "empty"),
        advancedEmpty: await runScene("advanced", "#new/office/cafe_internal_id", "empty"),
      };
      setLanguage("es");
      const spanish = await runScene("simple", "#new/office/cafe_internal_id", "");
      console.log(JSON.stringify({ ...english, spanish }));
    """.replace("__GUI_MODE__", file_url(JS / "gui-mode.js")) \
        .replace("__I18N__", file_url(JS / "i18n.js")) \
        .replace("__PREACT__", file_url(STATIC_DIR / "vendor" / "htm-preact-standalone.module.js")) \
        .replace("__NEW_SESSION__", file_url(JS / "new-session.js"))
    out = run_node(script)
    for key in ("first", "second"):
        # OFA-T17: an office opens on its areas, by their names; the entry of «+» folds them and brings them back.
        assert out[key] == {"initiallyVisible": True, "privacyInitiallyVisible": False,
                            "toggleLabel": "What this office can do", "toggleFromOwnKey": True,
                            "controlsPicker": True, "keyboardButton": True,
                            "keyboardActivation": key == "second",
                            "labels": ["Menu", "Notices"], "leakedIds": False, "foldedSaysSo": True,
                            "openAfterRoute": None, "choosingRequests": 0, "where": None, "selected": True}
    assert out["advanced"]["initiallyVisible"] is True
    assert out["advanced"]["privacyInitiallyVisible"] is True
    assert out["advanced"]["labels"] == ["Menu", "Notices"]
    assert out["area"]["initiallyVisible"] is True
    assert out["area"]["privacyInitiallyVisible"] is False
    # Simple mode keeps the area's privacy level reachable in the header.
    assert "Menu (Normal)" in out["area"]["where"]
    assert out["area"]["leakedIds"] is False
    # A hash-only round trip shows the areas again, also when the person had folded them.
    assert out["reroute"]["openAfterRoute"] is True
    # With no workflows there is nothing to unfold, so there is no toggle.
    assert out["empty"] == {"toggle": False, "picker": False, "strayHelp": False}
    assert out["advancedEmpty"] == {"toggle": False, "picker": False, "strayHelp": False}
    assert out["spanish"]["toggleFromOwnKey"] is True
    assert out["spanish"]["toggleLabel"] != out["first"]["toggleLabel"]
    assert out["spanish"]["controlsPicker"] is True
    assert out["spanish"]["labels"] == ["Menu", "Notices"]


def test_office_workflow_toggle_has_neutral_css_chevrons_for_both_states():
    css = (STATIC_DIR / "new-session.css").read_text(encoding="utf-8")
    assert ".ns-office-workflows-toggle::after" in css
    assert '.ns-office-workflows-toggle[aria-expanded="true"]::after' in css
    assert "border-right: 1.5px solid currentColor" in css
    assert "border-bottom: 1.5px solid currentColor" in css
    assert "transform: rotate(45deg)" in css
    assert "transform: rotate(-135deg)" in css
    assert 'content: ""' in css


def file_url(path: Path) -> str:
    return json.dumps(path.as_uri())


# The assertions below read Spanish text: select it before any module loads, whatever language the host has.
SPANISH_NAVIGATOR = ["--import", "data:text/javascript,Object.defineProperty(globalThis,'navigator',{value:{language:'es-MX'},configurable:true})"]


def run_node(script: str):
    result = subprocess.run(
        [NODE, *SPANISH_NAVIGATOR, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_parse_office_route():
    out = run_node(f"""
      import {{ officeHref, parseRoute }} from {file_url(JS / "route.js")};
      console.log(JSON.stringify({{
        office: parseRoute("#new/office/cafe"),
        area: parseRoute("#new/office/cafe/menu"),
        href: officeHref("cafe", "menu"),
      }}));
    """)
    assert out == {
        "office": {"section": "new", "id": None, "kind": "office", "office": "cafe", "area": None},
        "area": {"section": "new", "id": None, "kind": "office", "office": "cafe", "area": "menu"},
        "href": "#new/office/cafe/menu",
    }


def test_office_actions_link_to_scoped_routes():
    source = (STATIC_DIR / "extensions" / "offices" / "index.js").read_text(encoding="utf-8")
    assert 'href=${officeHref(officeId, area)}' in source
    assert "<${OfficeAskButton} officeId=${office.id} primary=${asksFirst} />" in source
    assert "<${OfficeAskButton} officeId=${office.id} area=${row.id} />" in source
    assert "<OfficeAskButton" not in source      # a bare tag is an empty HTML element in htm, not the component


def test_a_late_reply_never_lands_on_another_office():
    # Copilot's review of VOF-T03: a reply that came back after the route changed set the cloud question on the new
    # screen, and «Enviar» there posted confirm_cloud: true with the other office. No render harness here, so the
    # wiring is checked: each handler keeps its route key and checks it after every await.
    source = ui_text((JS / "new-session.js")).replace("\r\n", "\n")
    assert "const replyIsStale = (startKey) => !alive.current || officeRouteKey.current !== startKey;" in source
    for name in ("submit", "answerCloud", "resendSecret"):
        body = source.split(f"  async function {name}(", 1)[1].split("\n  }\n", 1)[0]
        assert "const startKey = officeRouteKey.current;" in body, name
        assert body.count("replyIsStale(startKey)") >= body.count("await ") + 1, name
        assert "if (!alive.current) return;" not in body, name
    assert source.count("setPendingCloud({") == source.count("routeKey: startKey })") == 2
    assert "if (askedFor !== startKey) return;" in source
    # VOF-T04: after the one-time level question the cloud question goes through one helper that adds the same route
    # key, and every call hands it the key its handler started with.
    assert "const pending = { ...question, routeKey: startKey };" in source
    assert source.count("queuePendingCloud({") == source.count("}, startKey);") == 4      # UX-T28: a yes the server did not take
    body = source.split("  async function chooseOfficeLevel(", 1)[1].split("\n  }\n", 1)[0]
    assert "const startKey = officeRouteKey.current;" in body
    assert "const stale = () => replyIsStale(startKey) || startKey !== pending.routeKey" in body
    assert body.count("stale()") >= body.count("await ") + 1


def test_components_use_the_htm_form():
    # htm only calls a component written as <${Name} …>; <Name …> silently draws an empty, unknown element
    bare = re.compile(r"<[A-Z][A-Za-z0-9]*[\s/>]")
    found = []
    for path in sorted([*(STATIC_DIR / "js").rglob("*.js"), *(STATIC_DIR / "extensions").rglob("*.js")]):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("//", 1)[0] if not line.lstrip().startswith("*") else ""
            if bare.search(code):
                found.append(f"{path.relative_to(STATIC_DIR).as_posix()}:{number}")
    assert found == []


@needs_node
def test_other_new_routes_unchanged():
    out = run_node(f"""
      import {{ parseRoute }} from {file_url(JS / "route.js")};
      console.log(JSON.stringify(["#new/team/v-1", "#new/plan/p-1", "#new/run/r-1"].map(parseRoute)));
    """)
    assert out == [
        {"section": "new", "id": "v-1", "kind": "team"},
        {"section": "new", "id": "p-1", "kind": "plan"},
        {"section": "new", "id": "r-1"},
    ]


@needs_node
def test_selector_hidden_without_offices():
    out = run_node(f"""
      import {{ officeOptions }} from {file_url(JS / "new-session-model.js")};
      console.log(JSON.stringify(officeOptions({{ offices: [] }})));
    """)
    assert out == [{"value": "", "label": "Ninguna"}]
    source = ui_text((JS / "new-session.js"))
    assert "if (!Array.isArray(offices) || offices.length === 0) return null;" in source
    assert '<${OfficeSelector} offices=${officeList.offices} officeId=${officeId} officeArea=${officeArea} onSelect=${selectOffice} />' in source


@needs_node
def test_orchestrator_sends_the_office():
    out = run_node(f"""
      import {{ officeRequestBody }} from {file_url(JS / "new-session-model.js")};
      console.log(JSON.stringify(officeRequestBody("Menu and notice", "cafe")));
    """)
    assert out == {
        "text": "Menu and notice",
        "confirm_cloud": False,
        "approval_id": None,
        "office": "cafe",
    }
    source = ui_text((JS / "new-session.js"))
    assert "officeRequestBody(text, officeId, confirmCloud)" in source
    assert "(entries.length > 0 || officeId)" in source


@needs_node
def test_single_session_offers_office_workflows():
    out = run_node(f"""
      import {{ officeChoices }} from {file_url(JS / "office-chat-model.js")};
      const areas = [{{ id: "menu", name: "Menu" }}, {{ id: "notices", name: "Notices and replies" }}];
      const catalog = [
        {{ id: "weekly_menu", bundle: "cafe__menu", label: "Weekly menu" }},
        {{ id: "write_notice", bundle: "cafe__notices", label: "Write a notice" }},
        {{ id: "general_only", bundle: "general", label: "General" }},
      ];
      const shown = (only) => officeChoices({{ officeId: "cafe", areas, entries: catalog, only }}).map((item) => [item.area, item.name, item.entry.id]);
      console.log(JSON.stringify({{ all: shown(null), one: shown("menu") }}));
    """)
    assert out == {
        "all": [["menu", "Menu", "weekly_menu"], ["notices", "Notices and replies", "write_notice"]],
        "one": [["menu", "Menu", "weekly_menu"]],
    }
    source = ui_text((JS / "new-session.js"))
    assert "OfficeAreas" in source and "choices=${choices}" in source
    assert 'entry.bundle === officeId + "__" + area.id' in ui_text((JS / "office-chat-model.js"))
    assert "officeArea || (!routeChanged && sessionKind === \"single\")" in source
    assert 'if (officeId && officeArea && next === "orchestrator")' in source


@needs_node
def test_office_without_areas_does_not_load_the_global_catalog():
    out = run_node(f"""
      import {{ loadCatalog }} from {file_url(JS / "new-session-model.js")};
      const paths = [];
      const entries = await loadCatalog({{
        get: async (path) => {{ paths.push(path); return []; }},
        bundles: [],
      }});
      console.log(JSON.stringify({{ entries, paths }}));
    """)
    assert out == {"entries": [], "paths": []}


@needs_node
def test_office_level_words_match_the_offices_view():
    out = run_node(f"""
      const mafUi = await import({file_url(STATIC_DIR / "js" / "i18n.js")});
      await import({file_url(STATIC_DIR / "extensions" / "offices" / "i18n.js")});
      mafUi.setLanguage("es");
      const {{ OFFICE_LEVEL_TEXT, officeLevelText }} = await import({file_url(JS / "new-session-model.js")});
      const {{ LEVEL_TEXT }} = await import({file_url(STATIC_DIR / "extensions" / "offices" / "model.js")});
      const scene = (...classes) => ({{ areas: classes.map((data_class) => ({{ data_class }})) }});
      console.log(JSON.stringify({{
        same: JSON.stringify(OFFICE_LEVEL_TEXT) === JSON.stringify(LEVEL_TEXT),
        normal: officeLevelText(scene("non_sensitive")),
        strictest: officeLevelText(scene("non_sensitive", "restricted", "sensitive")),
        sensitive: officeLevelText(scene("non_sensitive", "sensitive")),
        none: officeLevelText(scene(null)),
      }}));
    """)
    assert out == {"same": True, "normal": "Normal", "strictest": "Solo local", "sensitive": "Sensible",
                   "none": "Sin nivel"}


@needs_node
def test_no_cloud_for_a_protected_office():
    out = run_node(f"""
      import {{
        officeAllowsCloud, officeConnectionData, officeExecutionModes, officeLimitNotice, officeModelOptions,
        officeModelValue,
      }} from {file_url(JS / "new-session-model.js")};
      const scene = {{ areas: [{{ data_class: "restricted" }}, {{ data_class: "non_sensitive" }}] }};
      const routing = {{ catalog_models: [
        {{ id: "local", provider: "ollama" }}, {{ id: "cloud", provider: "openai" }},
      ] }};
      const step = {{ step_id: "answer", model: "cloud", model_options: ["local", "cloud"] }};
      const connections = officeConnectionData({{ connections: [
        {{ id: "ollama" }}, {{ id: "openai" }}, {{ id: "claude_cli" }},
      ] }}, scene);
      const notice = officeLimitNotice({{ suggestions: [
        {{ id: "openai", kind: "model" }}, {{ id: "ollama", kind: "model" }},
        {{ id: "claude_cli", kind: "executor" }},
      ] }}, scene);
      console.log(JSON.stringify({{
        allowsCloud: officeAllowsCloud(scene),
        connections: connections.connections.map((item) => item.id),
        suggestions: notice.suggestions.map((item) => item.id),
        modes: officeExecutionModes(["auto", "local", "cloud"], officeAllowsCloud(scene)),
        options: officeModelOptions(step, routing, officeAllowsCloud(scene)),
        selected: officeModelValue(step, {{}}, routing, officeAllowsCloud(scene)),
      }}));
    """)
    assert out == {
        "allowsCloud": False,
        "connections": ["ollama"],
        "suggestions": ["ollama"],
        "modes": ["auto", "local"],
        "options": ["local"],
        "selected": "",
    }


@needs_node
def test_fallback_line():
    out = run_node(f"""
      import {{ PlanDraftBody }} from {file_url(JS / "plan-draft.js")};
      const texts = (node) => {{
        const found = [];
        const walk = (item) => {{
          if (item === null || item === undefined || item === false || item === true) return;
          if (Array.isArray(item)) {{ item.forEach(walk); return; }}
          if (typeof item !== "object") {{ found.push(String(item)); return; }}
          walk(item.props && item.props.children);
        }};
        walk(node);
        return found;
      }};
      const draft = {{ goal: "Menu", tasks: [], fallback_reason: "office_not_normal" }};
      const mockDraft = {{ goal: "Menu", tasks: [], fallback_reason: "mock" }};
      const oldDraft = {{ goal: "Menu", tasks: [] }};
      console.log(JSON.stringify({{
        fallback: texts(PlanDraftBody({{ draft, mode: "simple", catalog: [] }})),
        mock: texts(PlanDraftBody({{ draft: mockDraft, mode: "simple", catalog: [] }})),
        unchanged: texts(PlanDraftBody({{ draft: oldDraft, mode: "simple", catalog: [] }})),
      }}));
    """)
    assert "Esta oficina tiene áreas que no salen de tu equipo: preparé su plan por defecto" in out["fallback"]
    assert "En modo de prueba (sin gasto) uso el plan por defecto de la oficina" in out["mock"]
    assert not any("plan por defecto" in text for text in out["unchanged"])


@needs_node
def test_unknown_office_and_level_required_without_privacy_screen():
    out = run_node(f"""
      import {{ officeLevelRequiredText }} from {file_url(JS / "new-session-model.js")};
      console.log(JSON.stringify([
        officeLevelRequiredText({{ details: {{ reason: "office_level_required" }} }}),
        officeLevelRequiredText({{ details: {{ reason: "other" }} }}),
      ]));
    """)
    assert out == [
        "Esta área todavía no tiene nivel de privacidad: elígelo en «Privacidad»",
        "",
    ]
    source = ui_text((JS / "new-session.js"))
    assert 'if (!officeList.offices.some((office) => office.id === officeId))' in source
    assert 'navigate("new")' in source and "Esa oficina ya no está." in source
    assert "officeLevelRequiredText(failure)" in source and "dispatch({ type: \"notice\", text }, { keepDraft: true })" in source


class NewSessionDouble:
    def __init__(self):
        self.calls = []

    def interpret(self, text, *, confirm_cloud=False, approval_id=None, office=None, cloud_model=None):
        self.calls.append(("interpret", text, confirm_cloud, approval_id, office))
        return {"text": text, "confirm_cloud": confirm_cloud, "approval_id": approval_id, "office": office}

    def draft_plan(self, text, *, confirm_cloud=False, approval_id=None, office=None, cloud_model=None):
        self.calls.append(("plan", text, confirm_cloud, approval_id, office))
        return {"text": text, "confirm_cloud": confirm_cloud, "approval_id": approval_id, "office": office}


@pytest.fixture
def env(tmp_path):
    settings = Settings(
        _env_file=None,
        local_dir=tmp_path / "local",
        worker_enabled=False,
        mock_mode=True,
        gemini_api_key="",
        openai_api_key="",
        openai_enabled=False,
        gui_token_file=tmp_path / "gui-token",
    )
    services = ApplicationServices.create(settings, bundles={}, dry_run=True)
    double = NewSessionDouble()
    services.new_session = double
    token = ensure_token(settings.gui_token_file)
    with TestClient(create_app(services=services), base_url="http://127.0.0.1") as client:
        yield SimpleNamespace(client=client, services=services, double=double, auth={"Authorization": f"Bearer {token}"})
    services.runs.close()


def test_interpret_and_plan_forward_office_to_service(env):
    interpret = env.client.post(
        "/gui/api/new-session/interpret",
        headers=env.auth,
        json={"text": "Menu and notice", "office": "cafe"},
    )
    plan = env.client.post(
        "/gui/api/new-session/plan",
        headers=env.auth,
        json={"text": "Menu and notice", "confirm_cloud": True, "office": "cafe"},
    )
    assert interpret.status_code == plan.status_code == 200
    assert interpret.json() == {
        "text": "Menu and notice", "confirm_cloud": False, "approval_id": None, "office": "cafe",
    }
    assert plan.json() == {
        "text": "Menu and notice", "confirm_cloud": True, "approval_id": None, "office": "cafe",
    }
    assert env.double.calls == [
        ("interpret", "Menu and notice", False, None, "cafe"),
        ("plan", "Menu and notice", True, None, "cafe"),
    ]


@needs_node
def test_office_selector_lives_in_composer_shell_and_simple_mode_hides_missing_ids():
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    new_session = json.dumps((JS / "new-session.js").as_uri())
    gui_mode = json.dumps((JS / "gui-mode.js").as_uri())
    ns_model = json.dumps((JS / "new-session-model.js").as_uri())
    i18n_mod = json.dumps((JS / "i18n.js").as_uri())
    script = DOM_PRELUDE + r"""
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const { setLanguage } = await import(__I18N__);
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { officeOptions } = await import(__NS_MODEL__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      setLanguage("en");
      const optionSimple = officeOptions({ offices: [{ id: "cafe_internal_id", name: "" }, { id: "bistro", name: "Bistro" }] }, "simple");
      const optionAdvanced = officeOptions({ offices: [{ id: "cafe_internal_id", name: "" }] }, "advanced");

      const runScene = async (mode, named) => {
        setCurrentMode(mode);
        location._hash = "#new/office/cafe_internal_id/area_internal_id";
        const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
        globalThis.fetch = async (path) => {
          if (path === "/gui/api/offices") {
            return reply({ offices: [{ id: "cafe_internal_id", name: named ? "Green Wheat" : "" }] });
          }
          if (path === "/gui/api/offices/cafe_internal_id") {
            return reply({
              id: "cafe_internal_id",
              name: named ? "Green Wheat" : "",
              areas: [{ id: "area_internal_id", name: named ? "Kitchen" : "" }],
            });
          }
          if (path === "/gui/api/offices/cafe_internal_id/scene") {
            return reply({ office: { id: "cafe_internal_id" }, areas: [{ data_class: "non_sensitive" }] });
          }
          if (path === "/gui/api/offices/cafe_internal_id/privacy") {
            return reply({ areas: [{ id: "area_internal_id", data_class: "non_sensitive", cloud_effective: true }] });
          }
          if (path.startsWith("/gui/api/workflows")) {
            return reply([{ id: "stock_check", bundle: "cafe_internal_id__area_internal_id", label: "Check stock" }]);
          }
          if (path.includes("/inputs")) return reply({ description: "Check stock", inputs: [] });
          if (path === "/gui/api/connections") return reply({ connections: [] });
          if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
          if (path === "/gui/api/runs/preview") return reply({ routing: { steps: [], catalog_models: [] }, steps: [], missing_inputs: [], empty_optional_inputs: [] });
          if (path.startsWith("/gui/api/runs")) return reply([]);
          throw new Error("Unexpected fake API request: " + path);
        };
        const root = document.createElement("div");
        render(html`<${NewSession} token="fake" mock=${true} />`, root);
        await waitUntil(() => allElements(root).some((node) => hasClass(node, "ns-office-chat")), 5000, "the office in " + mode);
        await waitUntil(() => root.textContent.includes(named ? "Kitchen" : (mode === "simple" ? "Normal" : "area_internal_id")),
          5000, "office detail in " + mode);
        const plus = allElements(root).find((node) => hasClass(node, "ns-plus"));
        plus.emit("click", { target: plus });
        await waitUntil(() => Boolean(allElements(root).find((node) => node.id === "ns-office-select")), 5000, "office selector in " + mode);
        const select = allElements(root).find((node) => node.id === "ns-office-select");
        const composer = allElements(root).find((node) => hasClass(node, "ns-composer"));
        const controls = allElements(root).find((node) => hasClass(node, "ns-box-controls"));
        const where = allElements(root).find((node) => hasClass(node, "ns-where"));
        const shell = allElements(root).find((node) => hasClass(node, "ns-composer-shell"));
        const context = allElements(root).find((node) => hasClass(node, "ns-composer-context"));
        const menu = allElements(root).find((node) => hasClass(node, "ns-plus-menu"));
        const insideMenu = menu ? allElements(menu).includes(select) : false;
        const insideComposer = composer ? allElements(composer).includes(select) : false;
        const insideControls = controls ? allElements(controls).includes(select) : false;
        const insideContext = context ? allElements(context).includes(select) : false;
        const insideShell = shell ? allElements(shell).includes(select) : false;
        const selectText = select.textContent;
        const whereText = where ? where.textContent : "";
        const pickerNode = allElements(root).find((node) => hasClass(node, "ns-office-areas"));
        const pickerText = pickerNode ? pickerNode.textContent : "";
        render(null, root);
        return { insideComposer, insideControls, insideContext, insideMenu, insideShell, selectText, whereText, pickerText };
      };

      const simpleUnnamed = await runScene("simple", false);
      const simpleNamed = await runScene("simple", true);
      const advancedUnnamed = await runScene("advanced", false);
      console.log(JSON.stringify({ optionSimple, optionAdvanced, simpleUnnamed, simpleNamed, advancedUnnamed }));
    """.replace("__PREACT__", preact).replace("__NEW_SESSION__", new_session) \
        .replace("__GUI_MODE__", gui_mode).replace("__NS_MODEL__", ns_model).replace("__I18N__", i18n_mod)
    out = run_node(script)
    assert out["optionSimple"][1]["label"] != "cafe_internal_id"
    assert out["optionSimple"][2] == {"value": "bistro", "label": "Bistro"}
    assert out["optionAdvanced"][1] == {"value": "cafe_internal_id", "label": "cafe_internal_id"}
    # OFA-T17: in an office nothing is above the box, so the select is in the menu of «+».
    assert out["simpleUnnamed"]["insideMenu"] is True and out["simpleUnnamed"]["insideShell"] is True
    assert out["simpleUnnamed"]["insideContext"] is False
    for text in (out["simpleUnnamed"]["selectText"], out["simpleUnnamed"]["whereText"], out["simpleUnnamed"]["pickerText"]):
        assert "cafe_internal_id" not in text
        assert "area_internal_id" not in text
    assert "Green Wheat" in out["simpleNamed"]["selectText"]
    assert "Green Wheat" in out["simpleNamed"]["whereText"] and "Kitchen" in out["simpleNamed"]["whereText"]
    assert "cafe_internal_id" in out["advancedUnnamed"]["selectText"]
    assert "cafe_internal_id" in out["advancedUnnamed"]["whereText"]
    assert "area_internal_id" in out["advancedUnnamed"]["whereText"]


@needs_node
def test_office_chip_above_the_box_changes_the_route_without_starting_anything():
    # Choosing an office in the context row only changes the route. Inside the office (OFA-T17) the same select is in «+».
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    script = DOM_PRELUDE + r"""
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      setCurrentMode("simple");
      location._hash = "#new";
      const writes = [];
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      globalThis.fetch = async (path, options = {}) => {
        if ((options.method || "GET") !== "GET") writes.push(options.method + " " + path);
        if (path === "/gui/api/offices") return reply({ offices: [{ id: "bakery", name: "Bakery" }] });
        if (path === "/gui/api/offices/bakery") return reply({ id: "bakery", name: "Bakery", areas: [{ id: "front", name: "Front" }] });
        if (path === "/gui/api/offices/bakery/scene") return reply({ office: { id: "bakery" }, areas: [{ data_class: "non_sensitive" }] });
        if (path === "/gui/api/offices/bakery/privacy") return reply({ areas: [{ id: "front", data_class: "non_sensitive", cloud_effective: true }] });
        if (path === "/gui/api/bundles") return reply([{ name: "general" }]);
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path === "/gui/api/connections") return reply({ connections: [] });
        if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
        if (path.startsWith("/gui/api/runs")) return reply([]);
        throw new Error("Unexpected fake API request: " + path);
      };
      const root = document.createElement("div");
      render(html`<${NewSession} token="fake" mock=${true} />`, root);
      const officeInContext = () => {
        const context = allElements(root).find((node) => hasClass(node, "ns-composer-context"));
        return context ? allElements(context).find((node) => node.id === "ns-office-select") : null;
      };
      await waitUntil(() => Boolean(officeInContext()), 5000, "office chip in the context row");
      const select = officeInContext();
      const optionTexts = allElements(select).filter((node) => node.localName === "option").map((node) => node.textContent.trim());
      select.value = "bakery";
      select.emit("change", { target: select, currentTarget: select });
      await waitUntil(() => location.hash === "#new/office/bakery", 5000, "office route");
      await waitUntil(() => allElements(root).find((node) => hasClass(node, "ns-where"))?.textContent.includes("Bakery"),
        5000, "where names the office");
      const plus = allElements(root).find((node) => hasClass(node, "ns-plus"));
      plus.emit("click", { target: plus });
      const chosen = () => allElements(root).find((node) => node.id === "ns-office-select");
      await waitUntil(() => chosen()?.value === "bakery", 5000, "the menu shows the chosen office");
      console.log(JSON.stringify({ optionTexts, hash: location.hash, value: chosen().value, above: Boolean(officeInContext()), writes }));
      render(null, root);
    """.replace("__PREACT__", preact).replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri())) \
        .replace("__GUI_MODE__", json.dumps((JS / "gui-mode.js").as_uri()))
    out = run_node(script)
    assert out["optionTexts"] == ["Sin oficina", "Bakery"]   # UX-T07: the chip says «No office» in simple mode
    assert out["hash"] == "#new/office/bakery" and out["value"] == "bakery" and out["above"] is False
    assert out["writes"] == []


def test_plus_menu_escape_also_works_from_the_help_beside_the_plus_button():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    slot = source[source.index('<div class="ns-control-slot ns-plus-slot"'):source.index('<div class="ns-plus-wrap"')]
    assert 'event.key === "Escape" && menuOpen' in slot and "menuButton.current?.focus()" in slot
