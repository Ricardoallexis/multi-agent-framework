# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T25: Teams, Packages, Evaluation, and Floor plan show readable names instead of raw codes."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"
FLOOR_PLAN = STATIC_DIR / "extensions" / "floor_plan"
PREACT = STATIC_DIR / "vendor" / "htm-preact-standalone.module.js"

FORBIDDEN_GLOSSARY = re.compile(
    r"\b(?:executor|ejecutor|team workspace|specialty|works halfway|funciona a medias|probe|bundle|words processed|gui_session_roots)\b",
    re.I,
)

HARNESS = r"""
class FakeNode {
  constructor(name, nodeType = 1, ownerDocument = null) {
    this.nodeType = nodeType;
    this.localName = name;
    this.nodeName = nodeType === 3 ? "#text" : String(name).toUpperCase();
    this.ownerDocument = ownerDocument;
    this.parentNode = null;
    this.childNodes = [];
    this._attributes = new Map();
    this._events = new Map();
    this.style = { cssText: "" };
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.type = "";
    this.id = "";
    this.data = "";
    this.onclick = this.oninput = this.onsubmit = this.onkeydown = this.onchange = this.onblur = this.onfocus = null;
  }
  get firstChild() { return this.childNodes[0] || null; }
  get nextSibling() {
    if (!this.parentNode) return null;
    const siblings = this.parentNode.childNodes;
    return siblings[siblings.indexOf(this) + 1] || null;
  }
  get attributes() { return [...this._attributes].map(([name, value]) => ({ name, value })); }
  get textContent() { return this.nodeType === 3 ? this.data : this.childNodes.map((child) => child.textContent).join(""); }
  set textContent(value) {
    if (this.nodeType === 3) { this.data = String(value); return; }
    this.childNodes.splice(0).forEach((child) => { child.parentNode = null; });
    if (String(value)) this.appendChild(this.ownerDocument.createTextNode(String(value)));
  }
  setAttribute(name, value) {
    if (value === false || value === null || value === undefined) { this._attributes.delete(name); return; }
    this._attributes.set(name, value === true ? "" : String(value));
  }
  getAttribute(name) { return this._attributes.has(name) ? this._attributes.get(name) : null; }
  hasAttribute(name) { return this._attributes.has(name); }
  removeAttribute(name) { this._attributes.delete(name); }
  appendChild(child) {
    if (child.parentNode) child.parentNode.removeChild(child);
    this.childNodes.push(child); child.parentNode = this; return child;
  }
  insertBefore(child, reference) {
    if (!reference) return this.appendChild(child);
    if (child.parentNode) child.parentNode.removeChild(child);
    const index = this.childNodes.indexOf(reference);
    if (index < 0) return this.appendChild(child);
    this.childNodes.splice(index, 0, child); child.parentNode = this; return child;
  }
  removeChild(child) {
    const index = this.childNodes.indexOf(child);
    if (index >= 0) this.childNodes.splice(index, 1);
    child.parentNode = null; return child;
  }
  addEventListener(type, callback, capture = false) { this._events.set(type + Boolean(capture), callback); }
  removeEventListener(type, _callback, capture = false) { this._events.delete(type + Boolean(capture)); }
  dispatchEvent(event) {
    event.target ||= this;
    let node = this;
    do {
      event.currentTarget = node;
      node._events.get(event.type + "false")?.call(node, event);
      node = event.bubbles ? node.parentNode : null;
    } while (node);
    return !event.defaultPrevented;
  }
  emit(type, extra = {}) {
    const event = { type, bubbles: false, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, ...extra };
    this.dispatchEvent(event);
    return event;
  }
  focus() {}
  scrollIntoView() {}
}
class FakeDocument {
  constructor() {
    this.documentElement = { lang: "" };
    this.body = this.createElement("body");
  }
  createElement(name) { return new FakeNode(name, 1, this); }
  createElementNS(_namespace, name) { return this.createElement(name); }
  createTextNode(value) { const node = new FakeNode("#text", 3, this); node.data = String(value); return node; }
  addEventListener() {}
  removeEventListener() {}
}
const storage = { getItem() { return null; }, setItem() {}, removeItem() {} };
globalThis.document = new FakeDocument();
globalThis.location = { pathname: "/", search: "", hash: "" };
globalThis.window = { location: globalThis.location, localStorage: storage, sessionStorage: storage, addEventListener() {}, removeEventListener() {} };
const allElements = (root) => {
  const found = [];
  const visit = (node) => { for (const child of node.childNodes || []) { found.push(child); visit(child); } };
  visit(root);
  return found;
};
const openText = (node) => {
  if (!node) return "";
  if (node.nodeType === 3) return node.data;
  if (node.localName === "details" && !node.hasAttribute("open")) {
    const summary = node.childNodes.find((child) => child.localName === "summary");
    return summary ? openText(summary) : "";
  }
  return node.childNodes.map(openText).join("");
};
const waitUntil = async (predicate, timeout = 5000, label = "UI state") => {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    if (predicate()) return;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  throw new Error("Timed out waiting for " + label);
};
"""


def run_node(script: str) -> dict:
    paths = {
        "__PREACT__": PREACT,
        "__I18N__": JS / "i18n.js",
        "__MODE__": JS / "gui-mode.js",
        "__READABLE__": JS / "readable-name.js",
        "__TEAMS__": JS / "teams.js",
        "__PACKAGES__": JS / "packages.js",
        "__PACKAGES_MODEL__": JS / "packages-model.js",
        "__EVALUATION__": JS / "evaluation.js",
        "__FLOOR_INDEX__": FLOOR_PLAN / "index.js",
        "__FLOOR_MODEL__": FLOOR_PLAN / "model.js",
        "__FLOOR_I18N__": FLOOR_PLAN / "i18n.js",
    }
    for key, path in paths.items():
        script = script.replace(key, json.dumps(path.as_uri()))
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", HARNESS + script],
        capture_output=True, text=True, encoding="utf-8", cwd=STATIC_DIR, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
def test_readable_name_rules():
    out = run_node(r"""
      const { readableName } = await import(__READABLE__);
      const samples = [
        "cafe__menu",
        "menu_writer",
        "menu-writer",
        "cafe__menu_writer-v2",
        "API_client",
        "HTTP__JSON_API",
        "café_rápido__árbol_ñandú",
        "sales",
        "",
        "   ",
        null,
        undefined,
        "___",
        "---",
      ];
      console.log(JSON.stringify(samples.map(readableName)));
    """)
    assert out == [
        "Cafe · Menu",
        "Menu writer",
        "Menu writer",
        "Cafe · Menu writer v2",
        "API client",
        "HTTP · JSON API",
        "Café rápido · Árbol ñandú",
        "Sales",
        "",
        "",
        "",
        "",
        "",
        "",
    ]


@needs_node
def test_teams_uses_readable_names_distinguishes_collisions_and_confirms_with_name_and_id():
    out = run_node(r"""
      const { render, html } = await import(__PREACT__);
      const { setLanguage } = await import(__I18N__);
      const { setCurrentMode } = await import(__MODE__);
      const { TeamList, Teams } = await import(__TEAMS__);
      setLanguage("es");

      const root = document.createElement("div");
      const listData = {
        teams: [
          { bundle: "cafe__menu", approved: null, pending: null },
          { bundle: "custom_team", name: "Equipo propio", approved: null, pending: null },
        ],
      };
      render(html`<${TeamList} data=${listData} mode="simple" />`, root);
      const simpleLinks = allElements(root).filter((n) => n.localName === "a")
        .map((a) => ({ text: a.textContent, href: a.getAttribute("href"), title: a.getAttribute("title") }));
      const simpleText = root.textContent;
      render(null, root);

      render(html`<${TeamList} data=${listData} mode="advanced" />`, root);
      const advancedRows = allElements(root).filter((n) => n.localName === "th" && n.getAttribute("scope") === "row")
        .map((th) => th.textContent);
      const advancedText = root.textContent;
      render(null, root);

      const collisionData = {
        teams: [
          { bundle: "menu_writer", approved: null, pending: null },
          { bundle: "menu-writer", approved: null, pending: null },
        ],
      };
      render(html`<${TeamList} data=${collisionData} mode="simple" />`, root);
      const collisionRows = allElements(root).filter((n) => n.localName === "th" && n.getAttribute("scope") === "row")
        .map((row) => ({ text: row.textContent, href: allElements(row).find((n) => n.localName === "a")?.getAttribute("href") }));
      render(null, root);

      const calls = [];
      const ok = (body) => ({ ok: true, status: 200, json: async () => body });
      globalThis.fetch = async (url, init = {}) => {
        calls.push({ url: String(url), method: init.method || "GET" });
        const clean = String(url).split("?")[0];
        if (clean === "/gui/api/teams") {
          return ok({
            teams: [{
              bundle: "cafe__menu",
              approved: null,
              pending: { id: "tmv-1234567890ab", version: 1, proposed_by: "user:ana" },
            }],
          });
        }
        if (clean === "/gui/api/teams/cafe__menu/org-chart") {
          return ok({ source: "proposed", version: 1, roots: [], positions: [], links: [], mermaid: "flowchart TD" });
        }
        if (clean === "/gui/api/teams/cafe__menu/versions") {
          return ok({ versions: [] });
        }
        if (clean === "/gui/api/teams/versions/tmv-1234567890ab/approve") {
          return ok({ id: "tmv-1234567890ab", status: "approved" });
        }
        return ok({});
      };

      setCurrentMode("advanced");
      render(html`<${Teams} token="tok" route=${{ section: "teams", id: "cafe__menu" }} />`, root);
      await waitUntil(() => allElements(root).some((n) => n.localName === "button" && n.textContent.includes("Aprobar propuesta")));
      await new Promise((resolve) => setTimeout(resolve, 150));
      const detailHeading = allElements(root).find((n) => n.localName === "h4")?.textContent || "";
      const approveBtn = allElements(root).find((n) => n.localName === "button" && n.textContent.includes("Aprobar propuesta"));
      approveBtn.emit("click");
      await waitUntil(() => allElements(root).some((n) => n.getAttribute("class") === "confirm"));
      const confirmBox = allElements(root).find((n) => n.getAttribute("class") === "confirm");
      const confirmText = confirmBox.textContent;
      const yesBtn = allElements(confirmBox).find((n) => n.localName === "button" && n.textContent.includes("Sí, aprobar"));
      yesBtn.emit("click");
      await waitUntil(() => calls.some((c) => c.method === "POST"));
      render(null, root);

      console.log(JSON.stringify({
        simpleLinks,
        simpleText,
        advancedRows,
        advancedText,
        collisionRows,
        detailHeading,
        confirmText,
        postUrls: calls.filter((c) => c.method === "POST").map((c) => c.url),
      }));
    """)
    assert out["simpleLinks"] == [
        {"text": "Cafe · Menu", "href": "#teams/cafe__menu", "title": "cafe__menu"},
        {"text": "Equipo propio", "href": "#teams/custom_team", "title": "custom_team"},
    ]
    assert "cafe__menu" not in out["simpleText"]
    assert "custom_team" not in out["simpleText"]
    assert any("Cafe · Menu" in row and "cafe__menu" in row for row in out["advancedRows"])
    assert any("Equipo propio" in row and "custom_team" in row for row in out["advancedRows"])
    assert len(out["collisionRows"]) == 2
    assert "Menu writer" in out["collisionRows"][0]["text"] and "menu_writer" in out["collisionRows"][0]["text"]
    assert "Menu writer" in out["collisionRows"][1]["text"] and "menu-writer" in out["collisionRows"][1]["text"]
    assert out["collisionRows"][0]["href"] == "#teams/menu_writer"
    assert out["collisionRows"][1]["href"] == "#teams/menu-writer"
    assert "Cafe · Menu" in out["detailHeading"] and "cafe__menu" in out["detailHeading"]
    assert "Cafe · Menu" in out["confirmText"] and "cafe__menu" in out["confirmText"]
    assert out["postUrls"] == ["/gui/api/teams/versions/tmv-1234567890ab/approve"]


@needs_node
def test_packages_uses_readable_names_distinguishes_collisions_and_confirms_removal():
    out = run_node(r"""
      const { render, html } = await import(__PREACT__);
      const { setLanguage } = await import(__I18N__);
      const { setCurrentMode } = await import(__MODE__);
      const { packageRows } = await import(__PACKAGES_MODEL__);
      const { Packages } = await import(__PACKAGES__);
      setLanguage("es");

      const modelRows = packageRows({
        packages: [
          { name: "cafe__menu", level: "data", state: "ok", source: "copy", source_label: "cafe.zip" },
          { name: "custom_pkg", display_name: "Recetas propias", level: "data", state: "ok", source: "copy", source_label: "r.zip" },
        ],
      }, "simple");

      const calls = [];
      const ok = (body) => ({ ok: true, status: 200, json: async () => body });
      const payload = {
        example_available: false,
        packages: [
          { name: "cafe__menu", level: "data", state: "ok", source: "copy", source_label: "cafe.zip" },
          { name: "menu_writer", level: "data", state: "ok", source: "copy", source_label: "a.zip" },
          { name: "menu-writer", level: "data", state: "ok", source: "copy", source_label: "b.zip" },
        ],
      };
      globalThis.fetch = async (url, init = {}) => {
        calls.push({ url: String(url), method: init.method || "GET" });
        if (init.method === "POST") return ok({ kept_data: true });
        return ok(payload);
      };

      const root = document.createElement("div");
      setCurrentMode("simple");
      render(html`<${Packages} token="tok" />`, root);
      await waitUntil(() => allElements(root).filter((n) => n.getAttribute("class")?.includes("package-row")).length === 3);
      const simpleRows = allElements(root).filter((n) => n.getAttribute("class")?.includes("package-row")).map((li) => ({
        nameEl: allElements(li).find((n) => n.getAttribute("class") === "package-name"),
        text: li.textContent,
      })).map((r) => ({ nameText: r.nameEl?.textContent, title: r.nameEl?.getAttribute("title"), text: r.text }));

      const firstRow = allElements(root).filter((n) => n.getAttribute("class")?.includes("package-row"))[0];
      allElements(firstRow).find((n) => n.localName === "button" && n.textContent.trim() === "Quitar").emit("click");
      await waitUntil(() => allElements(root).some((n) => n.getAttribute("class") === "package-confirm"));
      const confirmBox = allElements(root).find((n) => n.getAttribute("class") === "package-confirm");
      const confirmText = confirmBox.textContent;
      allElements(confirmBox).find((n) => n.localName === "button" && n.textContent.trim() === "Quitar").emit("click");
      await waitUntil(() => calls.some((c) => c.method === "POST"));

      setCurrentMode("advanced");
      await waitUntil(() => allElements(root).filter((n) => n.getAttribute("class")?.includes("package-row"))[0]?.textContent.includes("cafe__menu"));
      const advancedFirstRowText = allElements(root).filter((n) => n.getAttribute("class")?.includes("package-row"))[0].textContent;
      render(null, root);

      console.log(JSON.stringify({
        modelRows,
        simpleRows,
        confirmText,
        advancedFirstRowText,
        postUrls: calls.filter((c) => c.method === "POST").map((c) => c.url),
      }));
    """)
    assert out["modelRows"][0]["name"] == "cafe__menu"
    assert out["modelRows"][0]["displayName"] == "Cafe · Menu"
    assert out["modelRows"][1]["name"] == "custom_pkg"
    assert out["modelRows"][1]["displayName"] == "Recetas propias"

    cafe_row, writer_under, writer_dash = out["simpleRows"]
    assert cafe_row["nameText"] == "Cafe · Menu" and cafe_row["title"] == "cafe__menu"
    assert "cafe__menu" not in cafe_row["text"]
    assert writer_under["nameText"] == "Menu writer" and "menu_writer" in writer_under["text"]
    assert writer_dash["nameText"] == "Menu writer" and "menu-writer" in writer_dash["text"]
    assert "Cafe · Menu" in out["confirmText"] and "cafe__menu" in out["confirmText"]
    assert out["postUrls"] == ["/gui/api/packages/cafe__menu/remove"]
    assert "Cafe · Menu" in out["advancedFirstRowText"] and "cafe__menu" in out["advancedFirstRowText"]


@needs_node
def test_evaluation_hides_baseline_command_in_closed_details():
    out = run_node(r"""
      const { render, html } = await import(__PREACT__);
      const { setLanguage } = await import(__I18N__);
      const { Evaluation } = await import(__EVALUATION__);

      const calls = [];
      globalThis.fetch = async (url) => {
        calls.push(String(url));
        const clean = String(url).split("?")[0];
        if (clean === "/gui/api/evaluations/runs") {
          return { ok: true, status: 200, json: async () => ({ runs: [] }) };
        }
        if (clean === "/gui/api/evaluations/comparison") {
          return { ok: false, status: 404, json: async () => ({ detail: { code: "not_found", message: "No baseline" } }) };
        }
        return { ok: true, status: 200, json: async () => ({ sets: [] }) };
      };

      const readView = async (lang) => {
        setLanguage(lang);
        const root = document.createElement("div");
        render(html`<${Evaluation} token="tok" route=${{ section: "evaluation", id: "cafe__menu" }} />`, root);
        await waitUntil(() => allElements(root).some((n) => n.localName === "details"));
        const details = allElements(root).find((n) => n.localName === "details");
        const summary = allElements(details).find((n) => n.localName === "summary")?.textContent || "";
        const result = {
          visible: openText(root),
          full: root.textContent,
          summary,
          isOpen: details.hasAttribute("open"),
        };
        render(null, root);
        return result;
      };

      const es = await readView("es");
      const en = await readView("en");
      console.log(JSON.stringify({ es, en, calls }));
    """)
    for lang_out in (out["es"], out["en"]):
        assert lang_out["isOpen"] is False
        assert "multiagent eval baseline set" not in lang_out["visible"]
        assert "multiagent eval baseline set" in lang_out["full"]
    assert "Aún no hay una prueba de referencia con la que comparar." in out["es"]["visible"]
    assert out["es"]["summary"] == "Detalles para quien administra"
    assert out["en"]["summary"]
    assert any("set_name=cafe__menu" in url for url in out["calls"])


@needs_node
def test_floor_plan_uses_readable_names_and_distinguishes_collisions():
    out = run_node(r"""
      const { render, html } = await import(__PREACT__);
      const { setLanguage } = await import(__I18N__);
      const { setCurrentMode } = await import(__MODE__);
      await import(__FLOOR_I18N__);
      const model = await import(__FLOOR_MODEL__);
      const { FloorPlanView } = await import(__FLOOR_INDEX__);
      setLanguage("es");

      const scene = {
        schema: "maf.office-scene/1",
        office: { id: "cafe", name: "Example Café", state: "ready" },
        orchestrator: { enabled: false, state: "idle" },
        areas: [
          {
            id: "cafe__menu",
            name: "",
            data_class: "non_sensitive",
            state: "idle",
            members: [
              { id: "menu_drafter", kind: "agent", name: "menu_writer", role: "drafting", state: "idle" },
              { id: "reviewer", kind: "person", name: "Reviewer", role: "review", state: "idle" },
              { id: "a0m0", kind: "agent", name: "Agent 0-0", role: "", state: "idle" },
            ],
          },
        ],
        relations: [],
      };

      const collisionScene = {
        schema: "maf.office-scene/1",
        office: { id: "cafe", name: "Example Café", state: "ready" },
        orchestrator: { enabled: false, state: "idle" },
        areas: [
          {
            id: "front_desk",
            name: "",
            data_class: "non_sensitive",
            state: "idle",
            members: [
              { id: "menu_writer", kind: "agent", name: "menu_writer", state: "idle" },
              { id: "menu-writer", kind: "agent", name: "menu-writer", state: "idle" },
            ],
          },
          {
            id: "front-desk",
            name: "",
            data_class: "non_sensitive",
            state: "idle",
            members: [],
          },
        ],
        relations: [],
      };

      globalThis.fetch = async (url) => {
        const clean = String(url).split("?")[0];
        if (clean === "/gui/api/offices/cafe/scene") return { ok: true, status: 200, json: async () => scene };
        if (clean === "/gui/api/offices/col/scene") return { ok: true, status: 200, json: async () => collisionScene };
        return { ok: true, status: 200, json: async () => ({ offices: [
          { id: "office_a", name: "" },
          { id: "office_b", name: "" },
        ] }) };
      };

      const root = document.createElement("div");
      setCurrentMode("simple");
      render(html`<${FloorPlanView} token="tok" route=${{ section: "floor_plan", id: "cafe" }} />`, root);
      await waitUntil(() => allElements(root).some((n) => n.getAttribute("class")?.includes("floor-plan-node")));
      const simpleNodeTexts = allElements(root).filter((n) => n.getAttribute("class") === "floor-plan-node-title").map((n) => n.textContent);
      const simpleNodeTitles = allElements(root).filter((n) => n.getAttribute("class")?.includes("floor-plan-node"))
        .map((n) => allElements(n).find((c) => c.localName === "title")?.textContent || "");
      const simpleZoneTexts = allElements(root).filter((n) => n.getAttribute("class") === "floor-plan-zone-label").map((n) => n.textContent);
      const simpleZoneTitles = allElements(root).filter((n) => n.getAttribute("class") === "floor-plan-zone-group")
        .map((n) => allElements(n).find((c) => c.localName === "title")?.textContent || "");
      const simpleListText = allElements(root).filter((n) => n.parentNode?.localName === "ul" && n.localName === "li").map((n) => n.textContent);
      render(null, root);

      const svgText = (container) => allElements(container).filter((n) => n.localName === "text").map((n) => n.textContent).join(" ");
      setCurrentMode("advanced");
      render(html`<${FloorPlanView} token="tok" route=${{ section: "floor_plan", id: "cafe" }} />`, root);
      await waitUntil(() => allElements(root).some((n) => n.getAttribute("class")?.includes("floor-plan-node")));
      const advancedOffice = allElements(root).find((n) => n.getAttribute("class") === "floor-plan-office")?.textContent || "";
      const advancedNodes = allElements(root).filter((n) => n.getAttribute("class")?.includes("floor-plan-node")).map(svgText);
      const advancedZones = allElements(root).filter((n) => n.getAttribute("class") === "floor-plan-zone-group").map(svgText);
      render(null, root);

      setCurrentMode("simple");
      render(html`<${FloorPlanView} token="tok" route=${{ section: "floor_plan", id: "col" }} />`, root);
      await waitUntil(() => allElements(root).some((n) => n.getAttribute("class")?.includes("floor-plan-node")));
      const colNodes = allElements(root).filter((n) => n.getAttribute("class")?.includes("floor-plan-node")).map(svgText);
      const colZones = allElements(root).filter((n) => n.getAttribute("class") === "floor-plan-zone-group").map(svgText);
      render(null, root);

      render(html`<${FloorPlanView} token="tok" route=${{ section: "floor_plan", id: null }} />`, root);
      await waitUntil(() => allElements(root).some((n) => n.getAttribute("class") === "floor-plan-offices"));
      const pickerLinks = allElements(root).filter((n) => n.localName === "a")
        .map((a) => ({ text: a.textContent, href: a.getAttribute("href"), title: a.getAttribute("title") }));
      render(null, root);

      console.log(JSON.stringify({
        pure: {
          writer: model.memberName({ id: "menu_drafter", name: "menu_writer" }),
          reviewer: model.memberName({ id: "reviewer", name: "Reviewer" }),
          hyphenPerson: model.memberName({ id: "a0m0", name: "Agent 0-0" }),
          areaIdOnly: model.areaName({ id: "cafe__menu" }),
          areaNamed: model.areaName({ id: "menu", name: "Menú del día" }),
          title: model.memberTitle({ id: "menu_drafter", name: "menu_writer", role: "drafting" }, { id: "cafe__menu" }),
          colList: model.describeScene(collisionScene, []),
        },
        simpleNodeTexts,
        simpleNodeTitles,
        simpleZoneTexts,
        simpleZoneTitles,
        simpleListText,
        advancedOffice,
        advancedNodes,
        advancedZones,
        colNodes,
        colZones,
        pickerLinks,
      }));
    """)
    assert out["pure"]["writer"] == "Menu writer"
    assert out["pure"]["reviewer"] == "Reviewer"
    assert out["pure"]["hyphenPerson"] == "Agent 0-0"
    assert out["pure"]["areaIdOnly"] == "Cafe · Menu"
    assert out["pure"]["areaNamed"] == "Menú del día"
    assert "Menu writer" in out["pure"]["title"] and "menu_drafter" in out["pure"]["title"]
    assert "Menu writer" in out["simpleNodeTexts"]
    assert "menu_writer" not in " ".join(out["simpleNodeTexts"])
    assert "menu_writer" not in " ".join(out["simpleListText"])
    assert "Menu writer" in " ".join(out["simpleListText"])
    assert "Cafe · Menu" in out["simpleZoneTexts"]
    assert "cafe__menu" in out["simpleZoneTitles"][0]
    assert "menu_drafter" in out["simpleNodeTitles"][0]
    assert "Example Café" in out["advancedOffice"] and "cafe" in out["advancedOffice"]
    assert any("menu_writer" in node for node in out["advancedNodes"])
    assert any("cafe__menu" in zone for zone in out["advancedZones"])
    assert any("menu_writer" in node for node in out["colNodes"]) and any("menu-writer" in node for node in out["colNodes"])
    assert any("front_desk" in zone for zone in out["colZones"]) and any("front-desk" in zone for zone in out["colZones"])
    assert "office_a" in out["pickerLinks"][0]["text"] and out["pickerLinks"][0]["href"] == "#floor_plan/office_a"
    assert "office_b" in out["pickerLinks"][1]["text"] and out["pickerLinks"][1]["href"] == "#floor_plan/office_b"
    col_list = " ".join(out["pure"]["colList"])
    assert "menu_writer" in col_list and "menu-writer" in col_list
    assert "front_desk" in col_list and "front-desk" in col_list


@needs_node
def test_first_sentences_glossary_and_i18n_parity():
    out = run_node(r"""
      const { render, html } = await import(__PREACT__);
      const { setLanguage } = await import(__I18N__);
      const { setCurrentMode } = await import(__MODE__);
      const { Teams } = await import(__TEAMS__);
      const { Packages } = await import(__PACKAGES__);
      const { Evaluation } = await import(__EVALUATION__);
      await import(__FLOOR_I18N__);
      const { FloorPlanView } = await import(__FLOOR_INDEX__);
      const enTeams = (await import(new URL("../i18n/en/teams.js", __TEAMS__).href)).default;
      const esTeams = (await import(new URL("../i18n/es/teams.js", __TEAMS__).href)).default;
      const enPackages = (await import(new URL("../i18n/en/packages.js", __TEAMS__).href)).default;
      const esPackages = (await import(new URL("../i18n/es/packages.js", __TEAMS__).href)).default;
      const enEval = (await import(new URL("../i18n/en/evaluation.js", __TEAMS__).href)).default;
      const esEval = (await import(new URL("../i18n/es/evaluation.js", __TEAMS__).href)).default;
      const floorDict = (await import(__FLOOR_I18N__)).default;

      globalThis.fetch = async (url) => {
        const clean = String(url).split("?")[0];
        if (clean === "/gui/api/teams") return { ok: true, status: 200, json: async () => ({ teams: [] }) };
        if (clean === "/gui/api/packages") return { ok: true, status: 200, json: async () => ({ packages: [], example_available: false }) };
        if (clean === "/gui/api/evaluations") return { ok: true, status: 200, json: async () => ({ sets: [] }) };
        if (clean === "/gui/api/offices") return { ok: true, status: 200, json: async () => ({ offices: [{ id: "cafe", name: "Cafe" }] }) };
        if (clean === "/gui/api/offices/cafe/scene") return { ok: true, status: 200, json: async () => ({
          schema: "maf.office-scene/1", office: { id: "cafe", name: "Cafe" }, orchestrator: { enabled: false }, areas: [], relations: []
        }) };
        return { ok: true, status: 200, json: async () => ({}) };
      };

      const intros = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        setCurrentMode("simple");
        const root = document.createElement("div");

        render(html`<${Teams} token="tok" route=${{ section: "teams", id: null }} />`, root);
        const teamsIntro = allElements(root).find((n) => n.localName === "p" && n.getAttribute("class")?.includes("muted"))?.textContent || "";
        render(null, root);

        render(html`<${Packages} token="tok" />`, root);
        const packagesIntro = allElements(root).find((n) => n.localName === "p" && n.getAttribute("class")?.includes("muted"))?.textContent || "";
        render(null, root);

        render(html`<${Evaluation} token="tok" route=${{ section: "evaluation", id: null }} />`, root);
        const evalIntro = allElements(root).find((n) => n.localName === "p" && n.getAttribute("class")?.includes("muted"))?.textContent || "";
        render(null, root);

        render(html`<${FloorPlanView} token="tok" route=${{ section: "floor_plan", id: null }} />`, root);
        await waitUntil(() => allElements(root).some((n) => n.localName === "ul"));
        const floorPickerIntro = allElements(root).find((n) => n.localName === "p" && n.getAttribute("class")?.includes("muted"))?.textContent || "";
        render(null, root);

        render(html`<${FloorPlanView} token="tok" route=${{ section: "floor_plan", id: "cafe" }} />`, root);
        await waitUntil(() => allElements(root).some((n) => n.getAttribute("class")?.includes("floor-plan-drawing")));
        const floorPlanIntro = allElements(root).find((n) => n.localName === "p" && n.getAttribute("class")?.includes("muted"))?.textContent || "";
        render(null, root);

        intros[lang] = { teamsIntro, packagesIntro, evalIntro, floorPickerIntro, floorPlanIntro };
      }

      const keysOf = (obj) => Object.keys(obj).filter((k) => !k.startsWith("help.")).sort();
      console.log(JSON.stringify({
        intros,
        parity: {
          teams: JSON.stringify(keysOf(enTeams)) === JSON.stringify(keysOf(esTeams)),
          packages: JSON.stringify(keysOf(enPackages)) === JSON.stringify(keysOf(esPackages)),
          evaluation: JSON.stringify(keysOf(enEval)) === JSON.stringify(keysOf(esEval)),
          floor: JSON.stringify(keysOf(floorDict.en)) === JSON.stringify(keysOf(floorDict.es)),
        },
      }));
    """)
    assert all(out["parity"].values()), out["parity"]
    for lang in ("en", "es"):
        for name, sentence in out["intros"][lang].items():
            assert isinstance(sentence, str) and len(sentence.strip()) >= 12, (lang, name, sentence)
            assert not FORBIDDEN_GLOSSARY.search(sentence), (lang, name, sentence)


@needs_node
def test_touched_scripts_parse_and_have_no_unsafe_html_or_inline_styles():
    paths = [
        JS / "readable-name.js",
        JS / "teams.js",
        JS / "packages.js",
        JS / "packages-model.js",
        JS / "evaluation.js",
        FLOOR_PLAN / "model.js",
        FLOOR_PLAN / "index.js",
        FLOOR_PLAN / "i18n.js",
        I18N / "en" / "teams.js",
        I18N / "es" / "teams.js",
        I18N / "en" / "packages.js",
        I18N / "es" / "packages.js",
        I18N / "en" / "evaluation.js",
        I18N / "es" / "evaluation.js",
    ]
    for path in paths:
        result = subprocess.run([NODE, "--check", str(path)], capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, (path.name, result.stderr)
        source = path.read_text(encoding="utf-8")
        for bad in ("innerHTML", "dangerouslySetInnerHTML", "__html", "eval(", "style="):
            assert bad not in source, (path.name, bad)
