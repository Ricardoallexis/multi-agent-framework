# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T75: a chat that continued in another app is one row in every list: the sidebar, the page of its folder and the rows of a
phone. Names are invented; no real chat, folder or token is used."""
from __future__ import annotations

import json
import re

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_gui5_t48 import MODEL, run_node
from tests.test_sidebar_chat_links import A, B, C, launch, link, needs_node, scene as sidebar_scene
from tests.test_ux_t09 import scene as home_scene
from tests.test_ux_t12 import run_page

D = "gui-executor-" + "d" * 32
E = "gui-executor-" + "e" * 32
REVIEW_A = A + "-review-1"
REVIEW_B = B + "-review-1"
LINKS_PATH = "/gui/api/executors/launch-links"
FAILURES = ["404", "500", "network", "malformed"]


def chat(task_id: str, title: str, minute: int, **extra) -> dict:
    """A chat used after every link of these tests: an earlier one keeps its row below the new one (UX-T43)."""
    return {**launch(task_id, title), "updated_at": f"2026-12-10T10:{minute:02d}:00Z", **extra}


def review(task_id: str, parent: str, minute: int, *, role: str = "review", app: str = "copilot_cli", status: str = "submitted") -> dict:
    return chat(task_id, "Look at the work", minute, parent_task_id=parent, role=role, executor_id=app, status=status, state=status)


def answers(launches: list[dict], links) -> str:
    """The fake server of the page and of the phone: the launches, and the links (or the way their read fails)."""
    return f"""
  const LAUNCHES = {json.dumps(launches)};
  const LINKS = {json.dumps(links)};
  const linkReads = [];
  const fetchBefore = globalThis.fetch;
  globalThis.fetch = async (path, options = {{}}) => {{
    const url = String(path);
    const answer = (status, body) => ({{ ok: status < 400, status, json: async () => body }});
    if (url.startsWith({json.dumps(LINKS_PATH)})) {{
      linkReads.push(url);
      if (LINKS === "404" || LINKS === "500") return answer(Number(LINKS), {{ detail: "none" }});
      if (LINKS === "network") throw new TypeError("no network");
      if (LINKS === "malformed") return answer(200, {{ links: [{{ old_task_id: 42, new_task_id: {json.dumps(B)}, created_at: "never" }}] }});
      return answer(200, {{ links: LINKS }});
    }}
    if (url.startsWith("/gui/api/executors/launches")) return answer(200, {{ launches: LAUNCHES }});
    if (url.startsWith("/gui/api/sessions")) return answer(200, {{ sessions: [], hint: null }});
    if (url.startsWith("/gui/api/runs")) return answer(200, []);
    return fetchBefore(path, options);
  }};
"""


READ_PAGE = r"""
  const pageLists = () => ({
    top: byClass("project-page-chat").map((row) => text(one("side-title", row))),
    under: byClass("side-child-link").map((row) => [text(one("side-child-text", row)), row.getAttribute("href")]),
    toggles: byClass("side-sub-toggle").map(text), alerts: all().filter((node) => node.getAttribute?.("role") === "alert").length,
    reads: linkReads.length, errors });
"""


def folder_page(launches: list[dict], links, *, lang: str = "en") -> dict:
    return run_page(answers(launches, links) + READ_PAGE + f"""
  await mount("f-alpha", {{ lang: {json.dumps(lang)} }});
  console.log(JSON.stringify(pageLists()));
""", sessions=[])


READ_PHONE = r"""
  mount();
  const phoneRows = () => allElements(root).filter((node) => node.localName === "a" && hasClass(node, "ns-phone-row"));
  await waitUntil(() => phoneRows().length > 0, 5000, "the rows of the phone");
  await pause(60);
"""


def phone(launches: list[dict], links) -> dict:
    return home_scene(answers(launches, links) + READ_PHONE + r"""
  console.log(JSON.stringify({ top: phoneRows().map((node) => byClass("ns-phone-title", node).textContent.trim()),
    hrefs: phoneRows().map((node) => node.getAttribute("href")), reads: linkReads.length }));
""", phone=True)


# --- criteria 1 and 2: one row per conversation ----------------------------------------------------------------------------------

@needs_node
def test_two_linked_chats_are_one_first_level_row_in_the_three_lists():
    launches, links = [chat(A, "First", 1), chat(B, "Second", 2)], [link(A, B, 1)]
    assert sidebar_scene(launches, links)["top"] == ["First"]                # UX-T36: the row of the new chat has the title of the first one
    page = folder_page(launches, links)
    assert page["top"] == ["First"] and page["under"] == [["Before: First", "#new/exec/" + A]]
    assert page["errors"] == []
    idle = folder_page([launch(A, "First"), launch(B, "Second")], links)
    assert idle["top"] == ["First"] and idle["under"] == []                    # UX-T43: not used since the other one went on
    rows = phone(launches, links)
    assert rows["top"] == ["First"] and rows["hrefs"] == ["#new/exec/" + B]


@needs_node
def test_three_linked_chats_are_one_row_and_the_folder_page_has_both_old_ones_under_the_last():
    launches = [chat(A, "First", 1), chat(B, "Second", 2), chat(C, "Third", 3)]
    links = [link(A, B, 1), link(B, C, 2)]
    assert sidebar_scene(launches, links)["top"] == ["First"]
    page = folder_page(launches, links, lang="es")
    assert page["top"] == ["First"] and [row[0] for row in page["under"]] == ["Antes: First", "Antes: Second"]
    rows = phone(launches, links)
    assert rows["top"] == ["First"] and rows["hrefs"] == ["#new/exec/" + C]


# --- criterion 3: no chat is lost --------------------------------------------------------------------------------------------------

@needs_node
def test_a_link_to_a_chat_that_was_not_read_hides_nothing():
    launches, links = [chat(A, "First", 1), chat(B, "Second", 2)], [link(A, D, 1)]
    assert sorted(sidebar_scene(launches, links)["top"]) == ["First", "Second"]
    page = folder_page(launches, links)
    assert page["top"] == ["Second", "First"] and page["under"] == []
    assert phone(launches, links)["top"] == ["Second", "First"]


@needs_node
def test_two_chats_linked_in_a_circle_both_stay_on_the_phone_and_on_the_page():
    launches, links = [chat(A, "First", 1), chat(B, "Second", 2)], [link(A, B, 1), link(B, A, 2)]
    assert phone(launches, links)["top"] == ["Second", "First"]
    assert folder_page(launches, links)["top"] == ["Second", "First"]


@needs_node
def test_a_review_whose_chat_was_not_read_stays_as_a_row_of_its_own():
    launches, links = [chat(A, "First", 1), chat(B, "Second", 2), review(D + "-review-1", D, 3)], [link(A, B, 1)]
    assert sorted(sidebar_scene(launches, links)["top"]) == sorted(folder_page(launches, links)["top"])
    page = folder_page(launches, links)
    assert len(page["top"]) == 2 and "First" in page["top"] and page["under"] == [["Before: First", "#new/exec/" + A]]
    assert phone(launches, links)["top"] == ["Look at the work", "First"]


@needs_node
def test_a_chat_that_continued_in_another_folder_is_under_the_newest_one_in_that_folder():
    launches, links = [chat(A, "First", 1, folder_id="f-alpha"), chat(B, "Second", 2, folder_id="f-beta")], [link(A, B, 1)]
    out = run_page(answers(launches, links) + READ_PAGE + """
  await mount("f-beta");
  console.log(JSON.stringify(pageLists()));
""", sessions=[])
    assert out["top"] == ["First"] and out["under"] == [["Before: First", "#new/exec/" + A]]
    rows = phone(launches, links)
    assert rows["top"] == ["First"] and rows["hrefs"] == ["#new/exec/" + B]


# --- criterion 4: the read of the links fails -----------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("failure", FAILURES)
def test_when_the_links_cannot_be_read_the_lists_are_the_ones_of_before_and_say_nothing(failure):
    launches = [chat(A, "First", 1), chat(B, "Second", 3), review(REVIEW_B, B, 2)]
    page = folder_page(launches, failure)
    assert page["top"] == ["Second", "First"] and page["alerts"] == 0 and page["errors"] == [] and page["reads"] == 1
    rows = phone(launches, failure)
    assert rows["top"] == ["Second", "Look at the work", "First"] and rows["reads"] == 1


# --- criterion 5: the cap of the phone --------------------------------------------------------------------------------------------------

@needs_node
def test_the_phone_counts_its_three_rows_after_the_old_chats_are_taken_out():
    launches = [chat(A, "First", 8), chat(B, "Second", 9), chat(C, "Third", 10), chat(D, "Fourth", 2), chat(E, "Fifth", 1)]
    assert phone(launches, [link(A, B, 1), link(B, C, 2)])["top"] == ["First", "Fourth", "Fifth"]


@needs_node
def test_a_review_of_a_continued_chat_takes_no_row_of_the_phone_and_the_old_chat_in_use_lifts_the_row():
    launches = [chat(A, "First", 30), chat(B, "Second", 2), chat(C, "Third", 20), review(REVIEW_A, A, 40), chat(D, "Fourth", 1)]
    assert phone(launches, [link(A, B, 1)])["top"] == ["First", "Third", "Fourth"]


@needs_node
def test_without_links_the_model_gives_back_the_same_rows_in_the_same_order():
    launches = [chat(A, "First", 1), chat(B, "Second", 1), review(REVIEW_B, B, 1)]
    out = run_node(MODEL + f"""
      const rows = m.launchItems({json.dumps(launches)});
      console.log(JSON.stringify([rows, m.oneRowPerChat(rows), m.oneRowPerChat(undefined)]));
    """)
    assert out[0] == out[1] and len(out[0]) == 3 and out[2] == []


# --- criterion 6: whose review it is ----------------------------------------------------------------------------------------------------

REVIEWED = [chat(A, "First", 1), chat(B, "Second", 9, executor_id="claude_cli"), review(REVIEW_A, A, 2),
            review(A + "-analysis-1", A, 3, role="analysis", app="antigravity_cli"), review(REVIEW_B, B, 4, app="codex_cli")]


@needs_node
@pytest.mark.parametrize(("lang", "expected"), [
    ("en", ["Before: First", "Review · chat with Codex · Copilot · Complete", "Analysis · chat with Codex · Antigravity · Complete",
            "Review · Codex · Complete"]),
    ("es", ["Antes: First", "Revisión · chat con Codex · Copilot · Completada", "Análisis · chat con Codex · Antigravity · Completada",
            "Revisión · Codex · Completada"]),
])
def test_the_review_of_an_old_chat_names_its_app_and_the_ones_of_the_current_chat_stay_as_they_were(lang, expected):
    links = [link(A, B, 1)]
    assert [row["text"] for row in sidebar_scene(REVIEWED, links, lang=lang)["before"]] == expected
    page = folder_page(REVIEWED, links, lang=lang)
    assert page["top"] == ["First"] and [row[0] for row in page["under"]] == expected
    assert page["toggles"] == (["▸2 reviews, 1 analysis"] if lang == "en" else ["▸2 revisiones, 1 análisis"])


@needs_node
def test_the_fold_of_the_page_has_an_id_of_its_own_because_the_sidebar_draws_the_same_chat():
    out = run_page(answers(REVIEWED, [link(A, B, 1)]) + r"""
  await mount();
  const toggle = one("side-sub-toggle");
  const list = document.getElementById(toggle.getAttribute("aria-controls")) || all().find((node) => node.id === toggle.getAttribute("aria-controls"));
  const before = { id: toggle.getAttribute("aria-controls"), open: toggle.getAttribute("aria-expanded"), hidden: Boolean(list.hidden) };
  click(toggle);
  await pause(30);
  console.log(JSON.stringify({ before, after: { open: one("side-sub-toggle").getAttribute("aria-expanded"), hidden: Boolean(list.hidden) } }));
""", sessions=[])
    assert not out["before"]["id"].startswith("side-sub-")          # the prefix of the sidebar's own folds
    assert out["before"]["open"] == "false" and out["before"]["hidden"] is True
    assert out["after"] == {"open": "true", "hidden": False}


# --- criterion 7: one read, one validation, and it fits -----------------------------------------------------------------------------------

@needs_node
def test_each_list_reads_the_links_once_and_accepts_fields_it_does_not_know():
    launches, links = [chat(A, "First", 1), chat(B, "Second", 2)], [{**link(A, B, 1), "started": True, "later": {"x": 1}}]
    page = folder_page(launches, links)
    assert page["top"] == ["First"] and page["reads"] == 1
    rows = phone(launches, links)
    assert rows["top"] == ["First"] and rows["reads"] == 1
    assert sidebar_scene(launches, links)["top"] == ["First"]


@needs_node
def test_the_three_lists_share_one_check_of_the_links():
    good = link(A, B, 1)
    out = run_node(MODEL + f"""
      const good = {json.dumps(good)};
      const more = {{ ...good, started: false }};
      console.log(JSON.stringify([m.chatLinks({{ links: [] }}), m.chatLinks({{ links: [good, more] }}), m.chatLinks({{ links: [good, null] }}),
        m.chatLinks({{ links: [{{ ...good, old_task_id: 42 }}] }}), m.chatLinks({{ links: [{{ ...good, created_at: "never" }}] }}),
        m.chatLinks({{ links: "x" }}), m.chatLinks({{}}), m.chatLinks(null), m.chatLinks(undefined)]));
    """)
    assert out == [[], [good, {**good, "started": False}], None, None, None, None, None, None, None]
    for name in ("sidebar.js", "project-page.js", "new-session.js"):
        source = (STATIC_DIR / "js" / name).read_text(encoding="utf-8")
        assert re.search(r"import \{[^}]*\bchatLinks\b[^}]*\} from \"\./sidebar-model\.js\"", source) and "typeof link.old_task_id" not in source, name


LONG = "An invented long title " + "verylongword" * 18


def edge_pages() -> dict:
    """The folder's page (its fold open) and the home page of a phone, drawn with long titles, as HTML."""
    launches = [chat(A, LONG, 1), chat(B, "The new chat " + LONG, 9, executor_id="claude_cli"), chat(D, "Another chat", 5),
                *REVIEWED[2:]]
    links = [link(A, B, 1)]
    pages = {}
    for lang in ("en", "es"):
        pages["folder-" + lang] = run_page(SERIALIZE + answers(launches, links) + f"""
  await mount("f-alpha", {{ lang: {json.dumps(lang)} }});
  click(one("side-sub-toggle"));
  await pause(30);
  console.log(JSON.stringify({{ html: root.childNodes.map(toHtml).join("") }}));
""", sessions=[])["html"]
    pages["phone"] = home_scene(SERIALIZE + answers(launches, links) + READ_PHONE + """
  console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
""", phone=True)["html"]
    return pages


STYLES_READY = r"""
      const stylesReady = async () => {
        for (let i = 0; i < 1200; i++) {
          if (await evaluate(`document.readyState === "complete" && document.styleSheets.length > 0
            && getComputedStyle(document.documentElement).getPropertyValue("--target").trim() === "44px"`)) return;
          await new Promise((resolve) => setTimeout(resolve, 25));
        }
        throw new Error("the style sheets did not load");
      };
"""

MEASURE = r"""(() => {
  const shown = [...document.querySelectorAll(".project-page-chat, .side-child-link, .side-sub-toggle, .ns-phone-row")]
    .filter((node) => node.getClientRects().length > 0);
  const boxes = shown.map((node) => node.getBoundingClientRect());
  return { rows: shown.length, scroll: document.documentElement.scrollWidth - innerWidth,
    inside: boxes.every((box) => box.left >= -0.5 && box.right <= innerWidth + 0.5),
    wide: shown.filter((node) => node.scrollWidth > node.clientWidth + 1).length,
    minHeight: Math.min(...boxes.map((box) => box.height)) };
})()"""


@needs_node
@needs_edge
def test_the_page_and_the_phone_rows_fit_at_390_and_1280_px_in_edge(tmp_path):
    stored = tmp_path / "pages.json"
    stored.write_text(json.dumps(edge_pages()), encoding="utf-8")
    cases = _run_edge(STYLES_READY + f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(stored))}, "utf8"));
      for (const [name, width] of [["folder-en", 390], ["folder-es", 390], ["phone", 390], ["folder-en", 1280]]) {{
        await resize(width, 844);
        await load(`<main class="content">${{pages[name]}}</main>`, name === "phone" ? ".ns-phone-row" : ".project-page-chat");
        await stylesReady();
        cases.push({{ name, width, ...(await evaluate({json.dumps(MEASURE)})) }});
      }}
    """, tmp_path)
    assert [case["rows"] for case in cases] == [7, 7, 2, 7], cases     # two chats, the old one, the fold and its three rows; two chats
    for case in cases:
        assert case["scroll"] <= 0 and case["inside"] and case["wide"] == 0 and case["minHeight"] >= 44, case
