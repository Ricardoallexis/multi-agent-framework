# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T63: linked chats in the sidebar, using invented data and a fake DOM."""
from __future__ import annotations

import json

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_gui5_t48 import MODEL, UNTIL, needs_node, run_node
from tests.test_ux_t11 import run_scene


A = "gui-executor-" + "a" * 32
B = "gui-executor-" + "b" * 32
C = "gui-executor-" + "c" * 32
REVIEW = A + "-review-1"
STAMP = "2026-12-10T09:00:00Z"


def launch(task_id: str, title: str, *, status: str = "submitted") -> dict:
    return {"task_id": task_id, "title": title, "state": status, "status": status,
            "executor_id": "codex_cli", "folder_id": "f-alpha", "created_at": STAMP, "updated_at": STAMP}


def link(old: str, new: str, minute: int) -> dict:
    return {"old_task_id": old, "new_task_id": new, "created_at": f"2026-12-10T09:{minute:02d}:00Z"}


def scene(launches: list[dict], links: list[dict] | None, *, lang: str = "en", current: str = "") -> dict:
    data = {"sessions": [], "launches": launches, "runs": [], "boards": []}
    steps = f"""
      const answer = {json.dumps(links)};
      const originalFetch = globalThis.fetch;
      const reads = [];
      globalThis.fetch = async (path) => {{
        const url = String(path);
        if (url === "/gui/api/executors/launch-links") {{
          reads.push(url);
          return answer === null ? {{ ok: false, status: 503, json: async () => ({{}}) }}
            : {{ ok: true, status: 200, json: async () => ({{ links: answer }}) }};
        }}
        return originalFetch(path);
      }};
      location.hash = {json.dumps('#new/exec/' + current if current else '#new')};
      await settle();
      const chats = byClass("side-item").filter((node) => node.getAttribute("href")?.startsWith("#new/exec/"));
      const prior = byClass("side-child-link").filter((node) => node.getAttribute("href")?.startsWith("#new/exec/"));
      console.log(JSON.stringify({{
        top: chats.map((node) => text(one("side-title", node))),
        before: prior.map((node) => ({{ text: text(one("side-child-text", node)), href: node.getAttribute("href"),
          current: node.getAttribute("aria-current"), title: node.getAttribute("title"),
          dot: Boolean(one("status-dot", node)) }})),
        toggles: byClass("side-sub-toggle").map(text),
        reads, alerts: byClass("side-alert").map(text),
      }}));
    """
    return run_scene(steps, data=data, lang=lang, mode="advanced")


@needs_node
@pytest.mark.parametrize(("lang", "prefix"), [("en", "Before: "), ("es", "Antes: ")])
def test_new_chat_has_old_chat_beneath_it_with_status_link_and_current_mark(lang, prefix):
    out = scene([launch(A, "First"), launch(B, "Second")], [link(A, B, 1)], lang=lang, current=A)
    assert out["top"] == ["First"]                     # UX-T36: the row of the new chat has the title of the first one
    assert out["before"] == [{"text": prefix + "First", "href": "#new/exec/" + A,
                              "current": "page", "title": "First", "dot": True}]
    assert out["reads"] and out["toggles"] == []


@needs_node
def test_failed_launch_links_read_keeps_both_chats_without_alert():
    out = scene([launch(A, "First"), launch(B, "Second")], None)
    assert sorted(out["top"]) == ["First", "Second"]
    assert out["before"] == [] and out["alerts"] == []
    assert out["reads"]


@needs_node
@pytest.mark.parametrize("bad", [
    {"old_task_id": 42, "new_task_id": B, "created_at": STAMP},
    {"old_task_id": A, "new_task_id": B, "created_at": "not a date"},
])
def test_malformed_links_reply_keeps_the_last_good_links(bad):
    launches = [launch(A, "First"), launch(B, "Second")]
    data = {"sessions": [], "launches": launches, "runs": [], "boards": []}
    bus_uri = json.dumps((STATIC_DIR / "js" / "bus.js").as_uri())
    out = run_scene(f"""
      const originalFetch = globalThis.fetch;
      let answer = {{ links: {json.dumps([link(A, B, 1)])} }};
      globalThis.fetch = (path) => String(path) === "/gui/api/executors/launch-links"
        ? Promise.resolve({{ ok: true, status: 200, json: async () => answer }}) : originalFetch(path);
      await settle();
      const titles = () => byClass("side-item").filter((node) => node.getAttribute("href")?.startsWith("#new/exec/"))
        .map((node) => text(one("side-title", node)));
      const before = titles();
      answer = {{ links: [{json.dumps(bad)}] }};
      const bus = await import({bus_uri});
      bus.publishLocal({{ type: bus.EXECUTOR_LAUNCH_EVENT, task_id: {json.dumps(A)} }});
      await pause(1800);
      console.log(JSON.stringify({{ before, after: titles(), alerts: byClass("side-alert").length }}));
    """, data=data, mode="advanced")
    assert out == {"before": ["First"], "after": ["First"], "alerts": 0}


@needs_node
def test_three_changes_ten_links_and_a_cycle_keep_every_chat_and_review_summary():
    ids = ["gui-executor-" + format(i, "032x") for i in range(1, 12)]
    launches = [launch(task_id, f"Chat {i}") for i, task_id in enumerate(ids)]
    links = [link(ids[i], ids[i + 1], i + 1) for i in range(10)]
    out = run_node(MODEL + f"""
      const launches = {json.dumps(launches)};
      const links = {json.dumps(links)};
      const line = m.buildGroups(m.launchItems(launches, [], links)).flatMap((group) => group.items);
      const cycleLinks = [...links, {{ old_task_id: {json.dumps(ids[-1])}, new_task_id: {json.dumps(ids[0])},
        created_at: "2026-12-10T09:11:00Z" }}];
      const cycle = m.buildGroups(m.launchItems(launches, [], cycleLinks)).flatMap((group) => group.items);
      const review = m.launchItems([{{ ...launches[0], task_id: {json.dumps(REVIEW)}, parent_task_id: {json.dumps(A)}, role: "review" }}])[0];
      console.log(JSON.stringify({{
        line: line.map((item) => [item.title, (item.children || []).map((child) => child.title)]),
        cycle: cycle.map((item) => item.title),
        review: m.subagentSummary([review, {{ role: "continued", dot: "working" }}]),
      }}));
    """)
    assert out["line"] == [["Chat 0", [f"Chat {i}" for i in range(10)]]]
    assert sorted(out["cycle"]) == sorted(f"Chat {i}" for i in range(11))
    assert out["review"]["text"] == "1 review" and out["review"]["working"] is False


@needs_node
def test_a_review_of_a_chat_inside_a_cycle_stays_under_that_chat():
    launches = [launch(A, "First"), launch(B, "Second"), launch(REVIEW, "Review")]
    out = run_node(MODEL + f"""
      const rows = m.launchItems({json.dumps(launches)}, [], {json.dumps([link(A, B, 1), link(B, A, 2)])});
      console.log(JSON.stringify(m.nestChildren(rows).map((row) => [row.title, (row.children || []).map((child) => child.title)])));
    """)
    assert sorted(out) == [["First", ["Review"]], ["Second", []]]


@needs_node
def test_only_latest_valid_link_nests_old_chat_once_and_leaves_review_role_intact():
    launches = [launch(A, "First"), launch(B, "Second"), launch(C, "Third"), launch(REVIEW, "Review")]
    links = [link(A, B, 1), link(A, "missing", 3), link(A, C, 2), link(B, C, 1), link(REVIEW, C, 4)]
    out = run_node(MODEL + f"""
      const rows = m.launchItems({json.dumps(launches)}, [], {json.dumps(links)});
      const groups = m.buildGroups(rows).flatMap((group) => group.items);
      console.log(JSON.stringify({{
        old: rows.find((row) => row.key === "launch:" + {json.dumps(A)}),
        review: rows.find((row) => row.key === "launch:" + {json.dumps(REVIEW)}),
        roots: groups.map((row) => [row.title, (row.children || []).map((child) => child.title)]),
      }}));
    """)
    assert out["old"]["parentKey"] == "launch:" + C and out["old"]["role"] == "continued"
    assert out["review"]["parentKey"] == "launch:" + A and out["review"]["role"] == "review"
    # UX-T36: the newest way on from the first chat is not listed, so «Third» is a conversation of its own, with its own title.
    assert out["roots"] == [["Third", ["First", "Second", "Review"]]]


@needs_node
def test_an_old_chat_in_use_keeps_its_new_chat_in_view():
    """The person goes back to the old chat days after the switch: the rows that fold away are the idle ones."""
    others = [{**launch("gui-executor-" + format(i, "032x"), f"Other {i}"), "updated_at": f"2026-12-15T09:0{i}:00Z"}
              for i in range(6)]
    old = {**launch(A, "First", status="running"), "updated_at": "2026-12-16T09:00:00Z"}
    launches = [*others, old, launch(B, "Second")]
    out = scene(launches, [link(A, B, 1)])
    assert out["top"][0] == "First" and [row["text"] for row in out["before"]] == ["Before: First"]
    group = run_node(MODEL + f"""
      const rows = m.launchItems({json.dumps(launches)}, [], {json.dumps([link(A, B, 1)])});
      console.log(JSON.stringify(m.buildGroups(rows)[0].items.slice(0, m.GROUP_LIMIT).map((row) => row.title)));
    """)
    assert group[0] == "First"


@needs_node
def test_prior_chat_without_reviews_has_no_empty_toggle():
    out = scene([launch(A, "First", status="running"), launch(B, "Second")], [link(A, B, 1)])      # UX-T43: only one in use has its row
    assert out["top"] == ["First"] and out["toggles"] == []
    assert [row["text"] for row in out["before"]] == ["Before: First"]


@needs_node
def test_long_prior_title_uses_wrapping_link_and_mobile_target_rules():
    long_title = "An invented long title " + "verylongword" * 18
    out = scene([launch(A, long_title, status="running"), launch(B, "Second")], [link(A, B, 1)])
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    assert out["before"][0]["text"] == "Before: " + long_title
    assert ".side-child-link:focus-visible" in css
    assert ".side-child-text { min-width: 0; overflow-wrap: anywhere; }" in css
    assert ".side-child-link { display: flex; align-items: center; gap: 8px; min-height: var(--target);" in css
    assert "--target: 44px" in css


@needs_node
@needs_edge
def test_long_prior_chat_link_fits_and_is_keyboard_reachable_at_390_px(tmp_path):
    title = "A previous chat with " + "verylongword" * 18
    data = {"sessions": [], "launches": [launch(A, title, status="running"), launch(B, "New chat")], "runs": [], "boards": []}
    out = run_scene(UNTIL + SERIALIZE + f"""
      const originalFetch = globalThis.fetch;
      globalThis.fetch = (path) => String(path) === "/gui/api/executors/launch-links"
        ? Promise.resolve({{ ok: true, status: 200, json: async () => ({{ links: {json.dumps([link(A, B, 1)])} }}) }})
        : originalFetch(path);
      await settle();
      click(one("menu-only").childNodes[0]);
      await until(() => byClass("side-child-link").length === 1);
      console.log(JSON.stringify({{ html: root.childNodes.map(toHtml).join("") }}));
    """, data=data, narrow=True)
    stored = tmp_path / "sidebar.json"
    stored.write_text(json.dumps(out), encoding="utf-8")
    body = f"""
      const page = JSON.parse(readFileSync({json.dumps(str(stored))}, "utf8"));
      await resize(390, 844);
      await load(page.html, ".side-child-link");
      cases.push(await evaluate(`(() => {{
        const link = document.querySelector('.side-child-link');
        link.focus();
        const rect = link.getBoundingClientRect();
        return {{ height: rect.height, focused: document.activeElement === link,
          overflow: document.documentElement.scrollWidth - innerWidth,
          text: link.querySelector('.side-child-text')?.textContent }};
      }})()`));
    """
    (case,) = _run_edge(body, tmp_path)
    assert case["height"] >= 44 and case["focused"] is True
    assert case["overflow"] <= 0 and case["text"] == "Before: " + title
