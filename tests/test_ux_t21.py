# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T21: the unapproved-team notice names its area (OFA-T10: one notice for the whole office, the same in both modes)."""
from __future__ import annotations

import json
import re

from multiagent.gui import STATIC_DIR
from tests.test_ux_t15 import needs_node, run_node


I18N = STATIC_DIR / "extensions" / "offices" / "i18n.js"

NODE_BODY = r"""
  document.addEventListener = () => {};
  document.removeEventListener = () => {};
  const { setLanguage } = await import(__I18N__);
  const { setCurrentMode } = await import(__MODE__);
  const { render, html } = await import(__PREACT__);
  const { OfficesView } = await import(__VIEW__);
  const cfg = __CONFIG__;
  setLanguage(cfg.language); setCurrentMode(cfg.mode);
  const office = { id: "example", name: "Example", state: "ok" };
  const area = (id, name, href) => {
    const entry = { id, state: "idle", data_class: "non_sensitive", members: [],
      degraded: [{ code: "team_not_approved", fix: { label: "Approve the team", href } }] };
    if (name !== undefined) entry.name = name;
    return entry;
  };
  const scene = { office, orchestrator: { state: "idle" }, areas: cfg.areas.map((a) => area(a.id, a.name, a.href)) };
  const ok = (body) => ({ ok: true, status: 200, json: async () => body });
  globalThis.fetch = async (path) => {
    const url = String(path).split("?")[0];
    if (url === "/gui/api/offices") return ok({ offices: [office] });
    if (url.endsWith("/scene")) return ok(scene);
    return ok({ ...office, requirements: { areas: [] } });
  };
  const find = (root, cls) => allElements(root).filter((n) => hasClass(n, cls));
  const outsideFold = (node) => { for (let n = node.parentNode; n; n = n.parentNode) if (hasClass(n, "offices-area")) return false; return true; };
  const root = document.createElement("div");
  render(html`<${OfficesView} token="token" route=${null} />`, root);
  await waitUntil(() => find(root, "offices-area").length > 0);
  const lines = (nodes) => nodes.map((n) => ({ text: n.textContent.trim(),
    links: allElements(n).filter((c) => c.localName === "a").map((c) => c.textContent.trim()),
    hasHtml: allElements(n).some((c) => c.localName === "b") }));
  const outside = lines(find(root, "offices-degraded").filter(outsideFold));
  const inside = lines(find(root, "offices-degraded").filter((n) => !outsideFold(n)));
  console.log(JSON.stringify({ outside, inside }));
  render(null, root);
"""


def run(language="en", mode="simple", areas=None):
    config = {"language": language, "mode": mode, "areas": areas or [
        {"id": "work", "name": "Work", "href": "#new/team/version"},
        {"id": "review", "name": "Review", "href": ""}]}
    return run_node(NODE_BODY.replace("__CONFIG__", json.dumps(config)))


@needs_node
def test_simple_mode_notices_name_their_area_in_english():
    out = run()
    assert len(out["outside"]) == 1 and out["inside"] == []
    assert out["outside"][0]["text"].startswith("2 teams to approve: Work and Review"), out["outside"]
    assert out["outside"][0]["links"] == ["Review and approve Work"]        # «Review» has no address to open


@needs_node
def test_simple_mode_notices_name_their_area_in_spanish():
    out = run(language="es")
    assert len(out["outside"]) == 1
    assert out["outside"][0]["text"].startswith("Falta aprobar 2 equipos: Work y Review"), out["outside"]
    assert out["outside"][0]["links"] == ["Revisar y aprobar Work"]


@needs_node
def test_an_area_without_a_name_keeps_the_plain_sentence():
    out = run(areas=[{"id": "work", "href": "#new/team/version"}, {"id": "review", "name": "", "href": ""}])
    assert len(out["outside"]) == 1 and out["outside"][0]["links"] == ["Review and approve"]
    assert out["outside"][0]["text"].startswith("2 teams to approveReview and approve"), out["outside"]


@needs_node
def test_an_area_name_with_markup_is_shown_as_text():
    name = '<b>Work</b> "x"'
    out = run(areas=[{"id": "work", "name": name, "href": ""}])
    assert out["outside"][0]["text"].startswith(
        '1 team to approve: ' + name), out["outside"]
    assert not out["outside"][0]["hasHtml"]


@needs_node
def test_advanced_mode_has_the_same_single_notice():
    out = run(mode="advanced")
    assert out == run(mode="simple")


def test_the_new_key_exists_in_english_and_spanish_with_the_area_placeholder():
    source = I18N.read_text(encoding="utf-8")
    matches = re.findall(r'"ext\.offices\.team_not_approved_area":\s*"([^"]*)"', source)
    assert len(matches) == 2, matches
    assert all("{area}" in text for text in matches)
