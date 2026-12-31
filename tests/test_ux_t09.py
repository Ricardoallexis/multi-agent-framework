# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T09: a clean home page in simple mode. Under the box: the summary line, three suggestions (the first three STARTERS),
and the recent folders, folder sessions and conversations folded into one closed «Pick up something recent». On a phone
the three newest chats come first as rows. «＋» no longer lists the suggestions in simple mode; advanced stays as it was."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_ux_t07 import BAKERY, NO_OFFICES, SCENE, TWO_APPS, TWO_OPTIONS, run_node

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

FOLDERS = ('[{ id: "f1", name: "archive", path: "D:\\\\work\\\\archive", available: true, permission: "read" },'
           ' { id: "f2", name: "site", path: "D:\\\\work\\\\site", available: true, permission: "read" }]')
RUNS = ('[{ id: "r1", workflow_id: "weekly", project_name: "P", status: "completed", title: "Weekly report",'
        ' created_at: "2026-12-10T10:00:00Z", updated_at: "2026-12-10T10:30:00Z" }]')
SESSIONS = ('{ sessions: [{ id: "claude:s1", source: "claude", status: "finished", title: "Old chat", cwd: "D:\\\\work\\\\archive",'
            ' updated_at: "2026-12-09T10:00:00Z" }] }')
LAUNCHES = ('{ launches: [{ task_id: "t1", executor_id: "claude_cli", status: "running", title: "Fix the page",'
            ' updated_at: "2026-12-10T11:00:00Z" }, { task_id: "t2", executor_id: "claude_cli", status: "accepted", title: "Older launch",'
            ' updated_at: "2026-12-08T11:00:00Z" }] }')


def scene(steps: str, *, mode: str = "simple", offices: str = NO_OFFICES, phone: bool = False, hash_: str = "#new") -> dict:
    body = SCENE.replace("__SAVED__", "[]").replace("__MODE_NAME__", json.dumps(mode)).replace("__CONNECTIONS__", TWO_APPS) \
        .replace("__EXECUTORS__", TWO_OPTIONS).replace("__OFFICES__", offices)
    old_runs = 'if (path.startsWith("/gui/api/runs")) return reply([]);'
    old_sessions = 'if (path.startsWith("/gui/api/sessions")) return reply({ sessions: [] });'
    old_folders = 'if (path.startsWith("/gui/api/project-folders")) return reply({ folders: [] });'
    for old in (old_runs, old_sessions, old_folders):
        assert old in body
    body = body.replace(old_runs, 'if (path.startsWith("/gui/api/executors/launches")) return reply(' + LAUNCHES + ');\n    '
                        + old_runs.replace("reply([])", "reply(" + RUNS + ")"))
    body = body.replace(old_sessions, old_sessions.replace("reply({ sessions: [] })", "reply(" + SESSIONS + ")"))
    body = body.replace(old_folders, old_folders.replace("reply({ folders: [] })", "reply({ folders: " + FOLDERS + " })"))
    body = body.replace('location._hash = "#new";', "window.matchMedia = () => ({ matches: " + ("true" if phone else "false")
                        + ", addEventListener() {}, removeEventListener() {} });\n  location._hash = " + json.dumps(hash_) + ";")
    return run_node(body + steps + "\n  render(null, root);\n")


HELPERS = r"""
  const ancestors = (node) => { const list = []; for (let n = node.parentNode; n; n = n.parentNode) list.push(n); return list; };
  const inClosedDetails = (node) => ancestors(node).some((n) => n.localName === "details" && !n.hasAttribute?.("open") && !n.open);
  const suggestionButtons = () => allElements(root).filter((node) => node.localName === "button" && hasClass(node, "ns-suggestion"));
"""


@needs_node
def test_simple_home_has_three_suggestions_and_folds_the_recent_lists():
    out = scene(HELPERS + r"""
      await waitUntil(() => allElements(root).some((n) => hasClass(n, "ns-folders")), 5000, "the folders");
      await waitUntil(() => allElements(root).some((n) => hasClass(n, "ns-recent-card")), 5000, "the conversations");
      const folders = allElements(root).filter((n) => hasClass(n, "ns-folders") || hasClass(n, "ns-recent"));
      const fold = allElements(root).find((n) => n.localName === "details" && hasClass(n, "ns-resume"));
      console.log(JSON.stringify({
        outside: folders.filter((n) => !inClosedDetails(n)).length, inside: folders.length,
        open: Boolean(fold && (fold.hasAttribute?.("open") || fold.open)), summary: fold ? allElements(fold).find((n) => n.localName === "summary").textContent.trim() : "",
        suggestions: suggestionButtons().map((n) => n.textContent.trim()),
        folderCards: allElements(root).filter((n) => hasClass(n, "ns-folder-card")).length,
        recentCards: allElements(root).filter((n) => hasClass(n, "ns-recent-card")).length }));
    """)
    assert out["outside"] == 0 and out["inside"] >= 2          # criterion 1: nothing of the lists outside the closed details
    assert out["open"] is False and out["summary"] == "Pick up something recent"
    assert out["suggestions"] == ["Use a guided flow", "Resume previous work", "Help"]    # criterion 3: the first three STARTERS
    assert out["folderCards"] == 2 and out["recentCards"] >= 1    # criterion 2: the same folders and conversations are inside


@needs_node
def test_a_suggestion_writes_its_text_in_the_box_and_sends_nothing():
    out = scene(HELPERS + r"""
      await waitUntil(() => suggestionButtons().length === 3, 5000, "the suggestions");
      const before = calls.length;
      click(suggestionButtons()[1]);
      await waitUntil(() => byId("ns-composer-input").value === "Resume previous work", 5000, "the text in the box");
      await pause(120);
      console.log(JSON.stringify({ value: byId("ns-composer-input").value,
        writes: calls.slice(before).filter((call) => call.method !== "GET").length }));
    """)
    assert out == {"value": "Resume previous work", "writes": 0}


@needs_node
def test_sending_a_suggestions_exact_text_runs_its_starter_on_the_coordinator_home():
    # The plus menu of simple mode no longer lists the starters: sending a suggestion's text unchanged runs the starter's
    # local command (here «Help»), clears the box and writes nothing to the server. Edited text is an ordinary message.
    out = scene(HELPERS + r"""
      await waitUntil(() => Boolean(byClass("ns-office-chat")) && !byId("ns-composer-input").disabled, 5000, "the office");
      await pause(120);
      const before = calls.length;
      const field = byId("ns-composer-input");   // OFA-T17: an office draws no suggestions, but their exact text still works
      field.value = "Help";
      field.emit("input", { target: field, currentTarget: field });
      await waitUntil(() => byId("ns-composer-input").value === "Help", 5000, "the text in the box");
      await waitUntil(() => !byClass("ns-send").disabled, 5000, "the arrow is ready");
      byClass("ns-composer").emit("submit", { target: byClass("ns-composer") });
      await waitUntil(() => root.textContent.includes(t("new_session.office_chat_help")), 5000, "the help answer");
      await pause(120);
      console.log(JSON.stringify({ value: byId("ns-composer-input").value,
        writes: calls.slice(before).filter((call) => call.method !== "GET").length }));
    """, offices=BAKERY, hash_="#new/office/bakery")
    assert out == {"value": "", "writes": 0}


@needs_node
def test_plus_never_repeats_the_suggestions_of_the_page_and_keeps_them_in_advanced():
    # OFA-T17: the page of an office draws no suggestions, so there «＋» has them, once; the areas replace the guided flow.
    simple = scene(HELPERS + r"""
      await waitUntil(() => Boolean(byClass("ns-office-chat")), 5000, "the office");
      const entries = await plusEntries();
      console.log(JSON.stringify({ entries, drawn: suggestionButtons().length }));
    """, offices=BAKERY, hash_="#new/office/bakery")
    assert simple == {"entries": ["Add texts", "Resume previous work", "Help"], "drawn": 0}       # OFA-T26: «Add texts» is of the office
    advanced = scene(r"""
      await waitUntil(() => Boolean(byClass("ns-plus")), 5000, "the box");
      const entries = await plusEntries();
      console.log(JSON.stringify({ entries, fold: allElements(root).some((n) => n.localName === "details" && hasClass(n, "ns-resume")),
        suggestions: allElements(root).some((n) => hasClass(n, "ns-suggestion")) }));
    """, mode="advanced", offices=BAKERY, hash_="#new/office/bakery")
    assert {"Use a guided flow", "Resume previous work", "Help"} <= set(advanced["entries"])
    assert advanced["fold"] is False and advanced["suggestions"] is False      # advanced keeps today's home page


@needs_node
def test_the_page_of_an_office_draws_no_suggestions_nor_recent_lists():
    # OFA-T17: an office opens like a chat: its areas and the box. The lists stay on «New chat» and in the side bar.
    out = scene(HELPERS + r"""
      await waitUntil(() => Boolean(byClass("ns-office-chat")), 5000, "the office");
      await pause(150);
      const recent = allElements(root).filter((n) => hasClass(n, "ns-recent"));
      console.log(JSON.stringify({ n: suggestionButtons().length, recent: recent.length,
        outside: recent.filter((n) => !inClosedDetails(n)).length }));
    """, offices=BAKERY, hash_="#new/office/bakery")
    assert out == {"n": 0, "recent": 0, "outside": 0}


@needs_node
def test_suggestions_are_a_labelled_group_and_only_send_is_a_main_button():
    out = scene(HELPERS + r"""
      await waitUntil(() => suggestionButtons().length === 3, 5000, "the suggestions");
      const group = allElements(root).find((n) => hasClass(n, "ns-suggestions"));
      const primary = allElements(root).filter((n) => n.localName === "button" && hasClass(n, "btn") && !hasClass(n, "secondary")
        && !hasClass(n, "text") && !hasClass(n, "ns-send"));
      console.log(JSON.stringify({ label: group.getAttribute("aria-label"), role: group.getAttribute("role"),
        primaries: primary.map((n) => n.textContent.trim()), classes: suggestionButtons().map((n) => n.getAttribute("class") || "") }));
    """)
    assert out["label"] == "Suggestions" and out["role"] == "group"
    assert out["primaries"] == []
    assert all("secondary" in value for value in out["classes"])


@needs_node
def test_phone_shows_the_three_newest_chats_as_rows_that_open_their_chat():
    out = scene(HELPERS + r"""
      const rows = () => allElements(root).filter((n) => n.localName === "a" && hasClass(n, "ns-phone-row"));
      await waitUntil(() => rows().length === 3, 5000, "the three rows");
      console.log(JSON.stringify({ hrefs: rows().map((n) => n.getAttribute("href")), titles: rows().map((n) => n.textContent.trim()) }));
    """, phone=True)
    assert out["hrefs"] == ["#new/exec/t1", "#new/run/r1", "#new/exec/t2"] or out["hrefs"][0] == "#new/exec/t1"
    assert len(out["hrefs"]) == 3
    assert all(href.startswith(("#new/exec/", "#new/run/", "#sessions/")) for href in out["hrefs"])
    assert "Fix the page" in out["titles"][0]


@needs_node
def test_desktop_has_no_phone_rows():
    out = scene(HELPERS + r"""
      await waitUntil(() => suggestionButtons().length === 3, 5000, "the suggestions");
      await pause(150);
      console.log(JSON.stringify({ rows: allElements(root).filter((n) => hasClass(n, "ns-phone-row")).length,
        reads: calls.filter((call) => call.path.startsWith("/gui/api/executors/launches")).length }));
    """)
    assert out == {"rows": 0, "reads": 0}


# --- source and style guards ---------------------------------------------------------------------------------------

def test_i18n_has_the_two_new_keys_in_english_and_spanish_next_to_related_keys():
    for lang, resume, suggestions in (("en", "Pick up something recent", "Suggestions"), ("es", "Retomar algo reciente", "Sugerencias")):
        lines = (STATIC_DIR / "i18n" / lang / "new-session.js").read_text(encoding="utf-8").splitlines()
        keys = [line.split('"')[1] for line in lines if line.strip().startswith('"new_session.')]
        for key, text in (("new_session.resume_recent", resume), ("new_session.suggestions", suggestions)):
            assert f'"{key}": "{text}"' in "\n".join(lines)
            assert keys.index(key) < len(keys) - 3          # not appended at the end of the dictionary


def test_the_source_folds_the_lists_and_hides_starters_from_plus_in_simple_mode():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    assert "ns-resume" in source and "ns-suggestions" in source and "ns-phone-row" in source
    assert "showStarters && !simpleBox" in source
    css = (STATIC_DIR / "new-session.css").read_text(encoding="utf-8")
    assert ".ns-welcome:has(> .ns-welcome-after)" in css


# --- geometry (Edge) ------------------------------------------------------------------------------------------------

@needs_node
@needs_edge
def test_the_box_is_centered_at_1280_and_the_phone_rows_fit_at_390_in_edge(tmp_path):
    from tests.test_gui5_t16 import run_edge
    body = r"""
        const markup = (phone) => `<main class="content" style="min-height:calc(100vh - 56px)"><div class="ns ns-welcome">
          <div class="ns-intro"><h1 class="ns-title">How can I help?</h1><svg class="ns-home-mark" viewBox="0 0 80 80"></svg></div>
          <div class="ns-composer-shell"><form class="ns-composer"><textarea id="ns-composer-input"></textarea>
            <div class="ns-box-controls"><button type="submit" class="btn ns-send">↑</button></div></form></div>
          <div class="ns-where"><span>Where: No office</span></div>
          <div class="ns-welcome-after"><div class="ns-suggestions" role="group">
            <button type="button" class="btn secondary ns-suggestion">Work on a workflow</button>
            <button type="button" class="btn secondary ns-suggestion">Continue a run</button>
            <button type="button" class="btn secondary ns-suggestion">Help</button></div>
            ${phone ? `<ul class="ns-phone-rows"><li><a class="ns-phone-row" href="#new/exec/a"><span class="ns-phone-title">One</span><span class="ns-phone-age">now</span></a></li>
              <li><a class="ns-phone-row" href="#new/exec/b"><span class="ns-phone-title">Two</span><span class="ns-phone-age">1 h ago</span></a></li>
              <li><a class="ns-phone-row" href="#new/exec/c"><span class="ns-phone-title">Three</span><span class="ns-phone-age">2 d ago</span></a></li></ul>` : ""}
            <details class="ns-resume"><summary>Pick up something recent</summary></details></div></div></main>`;
        await resize(1280, 800);
        await load(markup(false), ".ns-composer-shell");
        const wide = await evaluate(`(() => {
          const area = document.querySelector('.content').getBoundingClientRect();
          const box = document.querySelector('.ns-composer-shell').getBoundingClientRect();
          return { offset: ((box.top + box.bottom) / 2 - (area.top + area.bottom) / 2) / area.height,
            below: [...document.querySelectorAll('.ns-suggestion')].every(b => b.getBoundingClientRect().top > box.bottom) };
        })()`);
        await resize(390, 844);
        await load(markup(true), ".ns-phone-row");
        const narrow = await evaluate(`(() => {
          const rows = [...document.querySelectorAll('.ns-phone-row')];
          return { count: rows.length, scroll: document.documentElement.scrollWidth - innerWidth,
            minHeight: Math.min(...rows.map(r => r.getBoundingClientRect().height)),
            aboveFold: document.querySelector('.ns-resume').getBoundingClientRect().top > rows[2].getBoundingClientRect().bottom,
            aboveBox: document.querySelector('.ns-resume').getBoundingClientRect().bottom <= document.querySelector('.ns-composer-shell').getBoundingClientRect().top + .5,
            boxAtFoot: innerHeight - document.querySelector('.ns-composer-shell').getBoundingClientRect().bottom < 120 };
        })()`);
        cases.push({ wide, narrow });
    """
    (case,) = run_edge(body, tmp_path)
    assert abs(case["wide"]["offset"]) <= 0.15 and case["wide"]["below"], json.dumps(case)
    assert case["narrow"]["count"] == 3 and case["narrow"]["scroll"] <= 0 and case["narrow"]["minHeight"] >= 44 and case["narrow"]["aboveFold"], json.dumps(case)
    assert case["narrow"]["aboveBox"] and case["narrow"]["boxAtFoot"], json.dumps(case)      # on a phone the box keeps the foot; the rest is above it
