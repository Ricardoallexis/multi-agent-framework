# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T36: a chat that was stopped and goes on is still the same one: it keeps the title of the first chat, shows what came before
and is one row of the lists. What was written is in the box from its first draw, and «Fresh chat» never carries the beginning of a
command. The network and the clock are fakes."""
from __future__ import annotations

import json

import pytest

from multiagent.gui import STATIC_DIR
from tests.test_chat_clear import AFTER_CLEAR
from tests.test_chat_switch import switch_scene
from tests.test_gui5_t48 import MODEL, run_node as run_model
from tests.test_gui5_t75 import folder_page, phone
from tests.test_gui_executor_chat_tracking import scene as launch_scene
from tests.test_gui_executor_reopen import needs_node, scene as reopen_scene
from tests.test_sidebar_chat_links import A, B, C, launch, link, scene as sidebar_scene
from tests.test_ux_t08 import run_node
from tests.test_ux_t34 import STOPPED

JS = STATIC_DIR / "js"
pytestmark = needs_node


# --- 1: the chat that goes on after a stop -----------------------------------------------------------------------------

# The server of these scenes keeps every chat by its own words, stopped, and the link that each launch makes.
GOES_ON = STOPPED + r"""
  const LINKS = "/gui/api/executors/launch-links?limit=200";
  const launchOf = (id) => "/gui/api/executors/launch/" + id;
  const kept = [];
  const names = new Map();
  const chat = (id, text, answer) => { names.set(id, text); const base = ended("paused", "cancelled");
    api.routes["GET " + launchOf(id)] = () => reply({ ...base, task: { ...base.task, task_id: id }, request: { ...REQUEST, title: text, objective: text },
      turns: [{ by: "person", text, at: iso(T0) }, { by: "app", attempt: 1, outcome: "cancelled", summary: answer, at: iso(T0) }] }); };
  const linked = (from, to, extra = {}) => ({ old_task_id: from, old_state: "paused", old_wait: null, old_executor_id: "codex_cli",
    old_executor_label: null, old_turns_count: 2, old_title: names.get(from) || "", new_task_id: to, new_title: "x", new_executor_id: "codex_cli", new_executor_label: null,
    mode: "full", message_chars: 0, separate: true, started: true, created_at: iso(T0), ...extra });
  const ONE = "gui-executor-" + "1".repeat(32);
  const TWO = "gui-executor-" + "2".repeat(32);
  const folds = (root) => allByClass(root, "ns-before").map((node) => ({ open: allElements(node).find((item) => item.localName === "details").getAttribute("open") !== null,
    said: allByClass(node, "ns-msg").map((item) => item.childNodes.filter((child) => !hasClass(child, "sr-only")).map((child) => child.textContent).join("")),
    old: allElements(node).find((item) => item.localName === "a").getAttribute("href") }));
  // UX-T43: the chats before this one with the same app, as they are in its thread: what they say and the link to each one.
  const joinedChats = (root) => allByClass(root, "ns-joined-chat").map((node) => ({
    said: allByClass(node, "ns-msg").map((item) => item.childNodes.filter((child) => !hasClass(child, "sr-only")).map((child) => child.textContent).join("")),
    old: allElements(node).find((item) => item.localName === "a")?.getAttribute("href") ?? null }));
"""


def goes_on(steps: str) -> dict:
    return switch_scene(r"""
      chat(TASK_ID, "Fix the page title", "I began with the title.");
      api.routes["GET " + LINKS] = () => reply({ links: kept });
    """ + steps, before=GOES_ON)


def test_after_a_stop_the_chat_that_goes_on_keeps_the_title_and_shows_what_came_before_once_and_twice():
    out = goes_on(r"""
      const context = (id) => onContext(() => reply(contextOf({ task_id: id, state: "paused", previous_chat_max: 24000 })), "codex_cli", "gpt-test", launchOf(id));
      context(TASK_ID);
      api.routes["POST /gui/api/executors/launch"] = (body) => {
        const id = "gui-executor-" + body.launch_ref;
        chat(id, body.task, "Partly done: " + body.task);
        context(id);
        kept.unshift(linked(body.previous_chat.task_id, id, { mode: body.previous_chat.mode }));
        return reply({ task_id: id, status: { task: { state: "running" } } }, 202);
      };
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "en" });
      await waitUntil(() => Boolean(byClass(root, "ns-track")) && !box(root).disabled, 5000, "the stopped chat");
      const seen = { first: heading(root), steps: [] };
      for (const text of ["Now go on", "And the footer"]) {
        const from = location.hash;
        await sendNext(root, text);
        await waitUntil(() => location.hash !== from && joinedChats(root).some((chat) => chat.said.length > 0) && Boolean(byClass(root, "ns-track")), 5000, "the chat that goes on");
        await pause(150);
        seen.steps.push({ heading: heading(root), blocks: folds(root).length, chats: joinedChats(root), from });
      }
      console.log(JSON.stringify({ ...seen, posts: launches().length }));
      render(null, root);
    """)
    once, twice = out["steps"]
    assert out["first"] == "Fix the page title" and out["posts"] == 2
    assert once["heading"] == twice["heading"] == "Fix the page title"
    # The same app goes on: the messages of the chats before are in the same thread (UX-T43), with the link to each one.
    first = {"said": ["Fix the page title", "I began with the title."], "old": once["from"]}
    assert once["blocks"] == twice["blocks"] == 0 and once["chats"] == [first]
    assert twice["chats"] == [first, {"said": ["Now go on", "Partly done: Now go on"], "old": twice["from"]}]


def test_the_title_of_the_first_chat_is_there_at_once_after_going_on_and_when_the_page_opens_again():
    out = goes_on(r"""
      onContext(() => reply(contextOf({ state: "paused", previous_chat_max: 24000 })), "codex_cli", "gpt-test");
      api.routes["POST /gui/api/executors/launch"] = (body) => {
        const id = "gui-executor-" + body.launch_ref;
        chat(id, body.task, "Partly done");
        api.routes["GET " + LINKS] = () => new Promise(() => {});          // the links do not arrive
        return reply({ task_id: id, status: { task: { state: "running" } } }, 202);
      };
      const root = await stoppedChat();
      await sendNext(root, "Now go on");
      await waitUntil(() => location.hash !== "#new/exec/" + TASK_ID && Boolean(byClass(root, "ns-track")), 5000, "the chat that goes on");
      const now = heading(root);
      render(null, root);
      chat(ONE, "Now go on", "Partly done"); chat(TWO, "And the footer", "Partly done");
      kept.unshift(linked(ONE, TWO), linked(TASK_ID, ONE));
      api.routes["GET " + LINKS] = () => reply({ links: kept });
      const later = await reopen("#new/exec/" + TWO, { lang: "en" });     // this page never saw it
      await waitUntil(() => heading(later) === "Fix the page title" && joinedChats(later).filter((chat) => chat.old).length === 2, 5000, "the title of the first chat");
      console.log(JSON.stringify({ now, again: joinedChats(later).map((chat) => chat.old), ids: [TASK_ID, ONE].map((id) => "#new/exec/" + id) }));
      render(null, later);
    """)
    assert out["now"] == "Fix the page title" and out["again"] == out["ids"]


@pytest.mark.parametrize("why", ["nothing", "untitled", "circle"])
def test_a_chat_that_starts_from_nothing_or_whose_first_one_is_not_known_has_its_own_title(why):
    out = goes_on(r"""
      chat(ONE, "Now go on", "Partly done");
      kept.push(linked(TASK_ID, ONE, __WHY__ === "nothing" ? { mode: "none" } : __WHY__ === "untitled" ? { old_title: "" } : {}));
      if (__WHY__ === "circle") kept.push(linked(ONE, TASK_ID));
      const root = await reopen("#new/exec/" + ONE, { lang: "en" });
      await waitUntil(() => folds(root).length + joinedChats(root).length > 0, 5000, "the chat before");
      await pause(150);
      console.log(JSON.stringify({ heading: heading(root), folds: folds(root).length, joined: joinedChats(root).length, alerts: allElements(root).filter((node) => node.getAttribute?.("role") === "alert").length }));
      render(null, root);
    """.replace("__WHY__", json.dumps(why)))
    # UX-T43: what began from nothing is no thread with the chat before, so that one keeps its block.
    assert out == {"heading": "Now go on", "folds": int(why == "nothing"), "joined": int(why != "nothing"), "alerts": 0}


def test_a_chat_that_goes_on_in_another_app_keeps_the_title_and_its_fold_closed():
    out = goes_on(r"""
      chat(ONE, "Now go on", "Partly done");
      kept.push(linked(TASK_ID, ONE, { old_executor_id: "claude_cli" }));
      const root = await reopen("#new/exec/" + ONE, { lang: "en" });
      await waitUntil(() => heading(root) === "Fix the page title", 5000, "the title of the first chat");
      await pause(150);
      console.log(JSON.stringify({ folds: folds(root) }));
      render(null, root);
    """)
    assert [(fold["open"], fold["said"]) for fold in out["folds"]] == [(False, [])]


def test_the_links_back_to_the_first_chat_are_followed_in_order_and_never_in_a_circle():
    out = run_node(r"""
      const { conversationLinks } = await import(__MODEL__);
      const link = (from, to, mode = "full") => ({ old_task_id: from, new_task_id: to, mode });
      const line = (links, id) => conversationLinks(links, id).map((item) => item.old_task_id + item.new_task_id);
      console.log(JSON.stringify([line([], "c"), line([link("b", "c"), link("a", "b")], "c"), line([link("b", "c"), link("a", "b")], "a"),
        line([link("b", "c"), link("a", "b", "none")], "c"), line([link("b", "c", "none")], "c"), line([link("b", "a"), link("a", "b")], "a"),
        line([link("b", "c"), link("b", "a"), link("a", "b")], "c"), line(null, "a")]));
    """.replace("__MODEL__", json.dumps((JS / "chat-switch-model.js").as_uri())))
    assert out == [[], ["ab", "bc"], [], ["bc"], [], [], [], []]


THREE = [launch(A, "First"), launch(B, "Second"), launch(C, "Third")]


@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_three_lists_have_one_row_with_the_title_of_the_first_chat_once_and_twice(lang):
    once = sidebar_scene(THREE[:2], [link(A, B, 1)], lang=lang)
    assert once["top"] == ["First"] and once["before"] == []              # UX-T43: an earlier chat that nobody uses has no row below
    links = [link(B, C, 2), link(A, B, 1)]
    twice = sidebar_scene(THREE, links, lang=lang)
    assert twice["top"] == ["First"] and twice["before"] == []
    page = folder_page(THREE, links, lang=lang)
    assert page["top"] == ["First"] and page["under"] == []
    assert phone(THREE, links) | {"reads": 1} == {"top": ["First"], "hrefs": ["#new/exec/" + C], "reads": 1}


def test_a_search_finds_the_row_by_the_words_of_any_of_its_chats_and_nothing_goes_on_from_an_empty_start():
    out = run_model(MODEL + r"""
      const THREE = __THREE__;
      const links = __LINKS__;
      const rows = (list, query = "") => m.buildGroups(m.launchItems(THREE, [], list), query).flatMap((group) => group.items).map((item) => item.title);
      console.log(JSON.stringify({ found: ["first", "second", "third", "fourth"].map((query) => rows(links, query)),
        empty: rows([links[0], { ...links[1], mode: "none" }]), gone: rows([{ ...links[1], old_task_id: "gui-executor-gone" }]).sort() }));
    """.replace("__THREE__", json.dumps(THREE)).replace("__LINKS__", json.dumps([link(B, C, 2), link(A, B, 1)])))
    assert out["found"] == [["First"], ["First"], ["First"], []]
    assert out["empty"] == ["Second"] and out["gone"] == ["First", "Second", "Third"]


# --- 1b: a chat from which the person went on more than once ----------------------------------------------------------------

D = "gui-executor-" + "d" * 32
FOUR = [*THREE, launch(D, "Fourth")]


def test_a_chat_is_of_the_first_conversation_only_while_each_link_is_the_newest_of_its_old_chat():
    out = run_node(r"""
      const { conversationLinks, earlierLinks } = await import(__MODEL__);
      const link = (from, to, minute, mode = "full") => ({ old_task_id: from, new_task_id: to, mode, created_at: `2026-12-10T09:0${minute}:00Z` });
      const lines = (links, ids) => ids.map((id) => [conversationLinks, earlierLinks].map((read) => read(links, id).map((item) => item.old_task_id + item.new_task_id).join(" ")));
      const fork = [link("a", "c", 2), link("a", "b", 1)];
      const long = [link("a", "d", 3), link("b", "c", 2), link("a", "b", 1)];
      console.log(JSON.stringify({ fork: lines(fork, ["b", "c"]), again: lines([...fork].reverse(), ["b", "c"]), long: lines(long, ["b", "c", "d"]),
        fresh: lines([link("a", "c", 2, "none"), link("a", "b", 1)], ["b", "c"]),
        same: lines([link("a", "c", 1), link("a", "b", 1)], ["b", "c"]) }));
    """.replace("__MODEL__", json.dumps((JS / "chat-switch-model.js").as_uri())))
    assert out["fork"] == out["again"] == out["same"] == [["", "ab"], ["ac", "ac"]]
    assert out["long"] == [["", "ab"], ["bc", "ab bc"], ["ad", "ad"]]
    assert out["fresh"] == [["", "ab"], ["", ""]]


@pytest.mark.parametrize("launches, links, top", [
    (THREE, [link(A, C, 2), link(A, B, 1)], {C: "First", B: "Second"}),
    (FOUR, [link(A, D, 3), link(B, C, 2), link(A, B, 1)], {D: "First", C: "Second"}),
])
def test_two_ways_on_from_the_same_chat_never_have_the_same_title_in_the_three_lists(launches, links, top):
    side = sidebar_scene(launches, links)
    assert sorted(side["top"]) == sorted(top.values()) and side["before"] == []
    page = folder_page(launches, links)
    assert sorted(page["top"]) == sorted(top.values()) and page["under"] == []
    rows = phone(launches, links)
    assert dict(zip(rows["hrefs"], rows["top"])) == {"#new/exec/" + key: title for key, title in top.items()}


@pytest.mark.parametrize("launches, links, rows", [
    (THREE[:2], [link(A, C, 2), link(A, B, 1)], [["Second", ["First"]]]),              # the newest way on is not listed
    ([THREE[0], THREE[2]], [link(B, C, 2), link(A, B, 1)], [["First", []], ["Third", []]]),       # the one between is not: two rows
    ([THREE[0], THREE[2]], [{**link(B, C, 2), "old_title": "Second"}, {**link(A, B, 1), "old_title": "First"}], [["First", []], ["Third", []]]),
    # a title with something like a key: the row has the one of the link, without it, as the heading of the page
    (THREE, [{**link(B, C, 2), "old_title": "Second"}, {**link(A, B, 1), "old_title": "[REDACTED] one"}], [["[REDACTED] one", ["First", "Second"]]]),
])
def test_a_chat_that_the_list_does_not_have_never_gives_two_rows_the_same_title(launches, links, rows):
    out = run_model(MODEL + r"""
      const rows = m.nestChildren(m.launchItems(__LAUNCHES__, [], __LINKS__));
      console.log(JSON.stringify(rows.map((row) => [row.title, (row.children || []).map((child) => child.title)])));
    """.replace("__LAUNCHES__", json.dumps(launches)).replace("__LINKS__", json.dumps(links)))
    assert sorted(out) == rows


@pytest.mark.parametrize("listed", [THREE[1:], THREE[2:]])
def test_a_first_chat_too_old_for_the_list_still_gives_its_title_to_the_row_of_the_three_lists(listed):
    links = [{**link(B, C, 2), "old_title": "Second"}, {**link(A, B, 1), "old_title": "First"}]
    assert sidebar_scene(listed, links)["top"] == ["First"] and folder_page(listed, links)["top"] == ["First"]
    assert phone(listed, links)["top"] == ["First"]
    blank = [links[0], {**links[1], "old_title": ""}]                      # with no title there, the row has the one of its own chat
    assert sidebar_scene(listed, blank)["top"] == ["Third"]


def test_the_heading_follows_the_same_rule_and_what_came_before_the_other_way_on_stays():
    out = goes_on(r"""
      const THREE = "gui-executor-" + "3".repeat(32);
      chat(ONE, "Now go on", "Partly done"); chat(TWO, "And the footer", "Partly done"); chat(THREE, "Another way", "Partly done");
      const at = (minute) => ({ created_at: iso(T0 + minute * 60000) });
      kept.push(linked(TASK_ID, THREE, at(3)), linked(ONE, TWO, at(2)), linked(TASK_ID, ONE, at(1)));
      const seen = {};
      for (const [name, id] of Object.entries({ one: ONE, two: TWO, three: THREE })) {
        const root = await reopen("#new/exec/" + id, { lang: "en" });
        await waitUntil(() => joinedChats(root).some((chat) => chat.said.length > 0), 5000, "the chats before");
        await pause(150);
        seen[name] = { heading: heading(root), before: joinedChats(root).map((chat) => chat.old) };
        render(null, root);
      }
      console.log(JSON.stringify({ ...seen, ids: [TASK_ID, ONE].map((id) => "#new/exec/" + id) }));
    """)
    first, one = out["ids"]
    assert out["one"] == {"heading": "Now go on", "before": [first]}
    assert out["two"] == {"heading": "Now go on", "before": [first, one]}
    assert out["three"] == {"heading": "Fix the page title", "before": [first]}


@pytest.mark.parametrize("read", ["later", "failed", "at once"])
def test_a_title_the_page_remembered_goes_when_the_first_chat_went_on_another_way(read):
    out = goes_on(r"""
      onContext(() => reply(contextOf({ state: "paused", previous_chat_max: 24000 })), "codex_cli", "gpt-test");
      api.routes["POST /gui/api/executors/launch"] = (body) => {
        const id = "gui-executor-" + body.launch_ref;
        chat(id, body.task, "Partly done");
        kept.unshift(linked(TASK_ID, id, { created_at: iso(T0 + 60000) }));
        return reply({ task_id: id, status: { task: { state: "running" } } }, 202);
      };
      let root = await stoppedChat();
      await sendNext(root, "Now go on");
      await waitUntil(() => location.hash !== "#new/exec/" + TASK_ID && joinedChats(root).some((chat) => chat.said.length > 0), 5000, "the chat that goes on");
      const seen = { address: location.hash, first: heading(root) };
      kept.unshift(linked(TASK_ID, TWO, { created_at: iso(T0 + 120000) }));       // another way on from the first chat, in another window
      const bus = await import(__BUS__);
      bus.publishLocal({ type: bus.EXECUTOR_LAUNCH_EVENT, task_id: TWO });
      await waitUntil(() => heading(root) !== seen.first, 5000, "its own title");
      seen.open = heading(root);
      await pause(200);
      render(null, root);
      if (__READ__ === "failed") api.routes["GET " + LINKS] = () => refuse(500, "broken");
      if (__READ__ === "at once") api.routes["GET " + LINKS] = () => new Promise(() => {});
      root = await reopen(seen.address, { lang: "en" });
      await waitUntil(() => Boolean(byClass(root, "ns-track")), 5000, "the chat");
      await pause(150);
      console.log(JSON.stringify({ ...seen, again: heading(root) }));
      render(null, root);
    """.replace("__READ__", json.dumps(read)).replace("__BUS__", json.dumps((JS / "bus.js").as_uri())))
    # Once the links said it, the page does not go back to what it knew before, not even while it reads them again.
    assert out["first"] == "Fix the page title" and out["open"] == out["again"] == "Now go on"


@pytest.mark.parametrize("read", ["failed", "at once"])
def test_two_ways_on_made_in_this_page_never_have_the_same_heading_while_the_links_are_not_read(read):
    out = goes_on(r"""
      const context = (id) => onContext(() => reply(contextOf({ task_id: id, state: "paused", previous_chat_max: 24000 })), "codex_cli", "gpt-test", launchOf(id));
      context(TASK_ID);
      api.routes["POST /gui/api/executors/launch"] = (body) => {
        const id = "gui-executor-" + body.launch_ref;
        chat(id, body.task, "Partly done");
        context(id);
        return reply({ task_id: id, status: { task: { state: "running" } } }, 202);
      };
      api.routes["GET " + LINKS] = () => (__READ__ === "failed" ? refuse(500, "broken") : new Promise(() => {}));
      const goOn = async (text, from = "#new/exec/" + TASK_ID) => { const root = await reopen(from, { lang: "en" });
        await waitUntil(() => Boolean(byClass(root, "ns-track")) && !box(root).disabled, 5000, "the stopped chat");
        await pause(150);
        await sendNext(root, text);
        await waitUntil(() => location.hash !== from && Boolean(byClass(root, "ns-track")), 5000, "the chat that goes on");
        const seen = { address: location.hash, heading: heading(root) };
        render(null, root);
        return seen; };
      const one = await goOn("Now go on");
      const after = await goOn("And the footer", one.address);
      const two = await goOn("Another way");
      const later = {};
      for (const [name, address] of [["one", one.address], ["after", after.address], ["two", two.address]]) {
        const root = await reopen(address, { lang: "en" });
        await waitUntil(() => Boolean(byClass(root, "ns-track")), 5000, "the chat");
        await pause(150);
        later[name] = heading(root);
        render(null, root);
      }
      console.log(JSON.stringify({ made: [one.heading, after.heading, two.heading], later }));
    """.replace("__READ__", json.dumps(read)))
    assert out == {"made": ["Fix the page title"] * 3, "later": {"one": "Now go on", "after": "And the footer", "two": "Fix the page title"}}


# --- 1c: the chats before the one just before ---------------------------------------------------------------------------------

# UX-T43: the blocks are of the chats before a change of app, so the last chat of these chains goes on in another one.
CHAIN = r"""
  const IDS = [TASK_ID, ...Array.from({ length: 11 }, (_, index) => "gui-executor-" + (index + 1).toString(16).repeat(32))];
  const longChain = (count) => { IDS.slice(0, count).forEach((id, index) => { chat(id, index ? "Message " + index : "Fix the page title", "Answer " + index);
      if (index) kept.unshift(linked(IDS[index - 1], id, { new_title: "Message " + index, created_at: iso(T0 + index * 60000) })); });
    kept[0].new_executor_id = "claude_cli";
    return IDS[count - 1]; };
  const summary = (node) => allElements(node).find((item) => item.localName === "summary");
  const opened = async (node) => { const details = allElements(node).find((item) => item.localName === "details");
    details.open = true; details.emit("toggle"); details.emit("Toggle"); await pause(60); };
  const group = (root) => byClass(root, "ns-before-earlier");
  const inside = (root) => allByClass(group(root), "ns-before").filter((node) => node !== group(root));
  const readsOf = (id) => calls.filter((call) => call.method === "GET" && call.path === launchOf(id)).length;
"""


@pytest.mark.parametrize("lang, title, first", [
    ("en", "Earlier in this conversation · 10 chats", "1. Before, with Codex · 2 messages · Fix the page title"),
    ("es", "Antes en esta conversación · 10 chats", "1. Antes, con Codex · 2 mensajes · Fix the page title")])
def test_a_long_chain_has_one_closed_block_for_the_older_chats_and_each_one_is_told_apart(lang, title, first):
    out = goes_on(CHAIN + r"""
      const root = await reopen("#new/exec/" + longChain(12), { lang: __LANG__ });
      await waitUntil(() => Boolean(group(root)), 5000, "the folds");
      await pause(150);
      const details = allElements(group(root)).find((item) => item.localName === "details");
      const seen = { title: summary(group(root)).textContent.trim(), open: details.getAttribute("open") !== null,
        order: allByClass(root, "ns-before").indexOf(group(root)), last: folds(root).at(-1).old, reads: IDS.slice(1, 10).map(readsOf) };
      await opened(group(root));
      const rows = inside(root).map((node) => summary(node).textContent.trim());
      const still = IDS.slice(1, 10).map(readsOf);
      await opened(inside(root)[1]);
      await waitUntil(() => allByClass(inside(root)[1], "ns-msg").length > 0, 5000, "the messages");
      console.log(JSON.stringify({ ...seen, rows, still, one: IDS.slice(1, 10).map(readsOf),
        said: byClass(inside(root)[1], "ns-before-list").getAttribute("aria-label"), just: "#new/exec/" + IDS[10] }));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)))
    assert out["title"] == title and out["open"] is False and out["order"] == 0 and out["last"] == out["just"]
    assert out["reads"] == out["still"] == [0] * 9 and out["one"] == [1] + [0] * 8          # closed, it reads nothing
    assert len(out["rows"]) == len(set(out["rows"])) == 10 and out["rows"][0] == first
    assert out["rows"][1].startswith("2. ") and out["rows"][1].endswith(" · Message 1") and out["said"] == out["rows"][1]


@pytest.mark.parametrize("count, blocks", [(2, 0), (3, 0), (4, 1)])
def test_one_older_chat_is_shown_without_a_block(count, blocks):
    out = goes_on(CHAIN + r"""
      const root = await reopen("#new/exec/" + longChain(__COUNT__), { lang: "en" });
      await waitUntil(() => folds(root).length > 0, 5000, "the folds");
      await pause(150);
      console.log(JSON.stringify({ blocks: allByClass(root, "ns-before-earlier").length,
        rows: allByClass(root, "ns-before").filter((node) => !hasClass(node, "ns-before-earlier")).map((node) => summary(node).textContent.trim()) }));
      render(null, root);
    """.replace("__COUNT__", str(count)))
    plain = "Before, with Codex · 2 messages"
    assert out["blocks"] == blocks
    assert out["rows"] == ([f"1. {plain} · Fix the page title", f"2. {plain} · Message 1", plain] if blocks else [plain] * (count - 1))


# --- 1d: what the page says that the app received -------------------------------------------------------------------------------

@pytest.mark.parametrize("lang, all_of_it, only_last", [
    ("en", "Now Claude continues · received the full conversation", "Now Claude continues · received the previous chat, but not everything before it"),
    ("es", "Ahora sigue Claude · recibió toda la conversación", "Ahora sigue Claude · recibió el chat anterior, pero no todo lo de antes")])
def test_the_mark_says_the_full_conversation_only_when_all_of_it_went(lang, all_of_it, only_last):
    out = goes_on(CHAIN + r"""
      const id = longChain(3);
      const seen = [];
      for (const extra of [{ whole: true }, {}, { whole: false }]) {       // a server from before the field says nothing
        Object.assign(kept[0], { whole: undefined }, extra);
        const root = await reopen("#new/exec/" + id, { lang: __LANG__ });
        await waitUntil(() => Boolean(byClass(root, "ns-switch-mark")), 5000, "the mark");
        seen.push(byClass(root, "ns-switch-mark").getAttribute("aria-label"));
        render(null, root);
      }
      console.log(JSON.stringify({ seen }));
    """.replace("__LANG__", json.dumps(lang)))
    assert out["seen"] == [all_of_it, all_of_it, only_last]


@pytest.mark.parametrize("lang, note", [("en", "Not everything from the chats before this one will be sent."),
                                        ("es", "No se enviará todo lo de los chats anteriores a este.")])
def test_the_card_says_when_the_full_conversation_leaves_an_earlier_chat_out(lang, note):
    out = switch_scene(r"""
      const shown = [];
      for (const whole of [false, true]) {
        const data = contextOf();
        onContext(() => reply({ ...data, full: { ...data.full, whole } }));
        const root = await open({ lang: __LANG__, mode: "simple" });
        await openCard(root);
        for (const kind of ["full", "summary"]) { await pickContext(root, kind); shown.push(sw(root).textContent.includes(__NOTE__)); }
        render(null, root);
      }
      console.log(JSON.stringify({ shown }));
    """.replace("__LANG__", json.dumps(lang)).replace("__NOTE__", json.dumps(note)))
    assert out["shown"] == [True, False, False, False]


# --- 2: the first draw of the box --------------------------------------------------------------------------------------

@pytest.mark.parametrize("ends", ["submitted", "paused"])
def test_the_box_of_a_chat_has_its_text_before_any_other_read_ends(ends):
    out = reopen_scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5, __ENDS__ === "submitted" ? {} : { latest_result: null,
        task: { ...doneOf(Date.now(), 5).task, state: "paused", status: "paused", attempts: [{ attempt: 1, outcome: "cancelled", created_at: iso(Date.now()) }] } }));
      const { chatKey, keepText } = await import(__KEPT__);
      keepText(chatKey(TASK_ID), "And the footer?");
      const answered = globalThis.fetch;                       // only the status of the chat answers
      globalThis.fetch = (path, options) => (String(path) === STATUS_PATH ? answered(path, options) : new Promise(() => {}));
      const root = await reopen("#new/exec/" + TASK_ID);
      const drawn = [];
      for (let turn = 0; turn < 60 && drawn.length < 5; turn += 1) { await pause(5); if (box(root)) drawn.push(box(root).value); }
      console.log(JSON.stringify({ drawn, writes: writes().length }));
      render(null, root);
    """.replace("__ENDS__", json.dumps(ends)).replace("__KEPT__", json.dumps((JS / "kept-text.js").as_uri())))
    assert out == {"drawn": ["And the footer?"] * 5, "writes": 0}


@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("address, key", [("#new", ""), ("#new/office/bakery", "bakery")])
def test_the_box_of_a_new_chat_has_its_text_before_any_read_ends(mode, address, key):
    out = reopen_scene(r"""
      const { keepText, newChatKey } = await import(__KEPT__);
      keepText(newChatKey(__KEY__), "A new idea");
      globalThis.fetch = () => new Promise(() => {});
      const root = await reopen(__ADDRESS__, { mode: __MODE__ });
      const drawn = [];
      for (let turn = 0; turn < 60 && drawn.length < 5; turn += 1) { if (box(root)) drawn.push(box(root).value); await pause(5); }
      console.log(JSON.stringify(drawn));
      render(null, root);
    """.replace("__KEPT__", json.dumps((JS / "kept-text.js").as_uri())).replace("__KEY__", json.dumps(key))
       .replace("__ADDRESS__", json.dumps(address)).replace("__MODE__", json.dumps(mode)))
    assert out == ["A new idea"] * 5


# --- 3: the beginning of a command and «Fresh chat» --------------------------------------------------------------------

COMMANDS = [("/", ""), ("/cl", ""), ("/clear", ""), (" /LIMP", ""), ("/ruta/archivo revisa esto", "/ruta/archivo revisa esto"),
            ("/clear the table", "/clear the table")]


@pytest.mark.parametrize("text, clean", COMMANDS)
def test_a_fresh_chat_takes_a_real_text_and_never_the_beginning_of_a_command(text, clean):
    out = reopen_scene(AFTER_CLEAR + r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5));
      const root = await reopen("#new/exec/" + TASK_ID);
      await waitFor(() => Boolean(box(root)) && !box(root).disabled, "the chat");
      type(root, __TEXT__);
      await pause(150);
      await clearFromMenu(root);
      const clean = box(root).value;
      location.hash = "#new/exec/" + TASK_ID;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")) && !box(root).disabled, "the old chat");
      await pause(150);
      console.log(JSON.stringify({ clean, old: box(root).value, writes: writes().length }));
      render(null, root);
    """.replace("__TEXT__", json.dumps(text)))
    assert out == {"clean": clean, "old": "", "writes": 0}


@pytest.mark.parametrize("text, clean", [("/", ""), ("/ruta/archivo revisa esto", "/ruta/archivo revisa esto")])
def test_a_chat_that_was_launched_on_this_screen_starts_again_in_the_same_way(text, clean):
    out = launch_scene(AFTER_CLEAR + r"""
      const run = await launchAndHold({ appearsAt: 0 });
      run.release(reply({ task_id: run.taskId, launch: { outcome: "submitted" }, status: finished(run) }));
      api.routes["GET /gui/api/executors/launch/" + run.taskId] = () => reply(finished(run));
      await waitFor(() => !box(run.root).disabled, "the box of the finished chat");
      type(run.root, __TEXT__);
      await pause(150);
      await clearFromMenu(run.root);
      console.log(JSON.stringify({ clean: box(run.root).value, posts: launches().length }));
      render(null, run.root);
    """.replace("__TEXT__", json.dumps(text)))
    assert out == {"clean": clean, "posts": 1}


def test_a_command_that_was_begun_in_the_new_chat_does_not_come_back_with_a_fresh_one():
    out = reopen_scene(AFTER_CLEAR + r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5));
      const root = await reopen("#new");
      await waitFor(() => Boolean(box(root)) && !box(root).disabled, "the new chat");
      type(root, "/");
      await pause(150);
      location.hash = "#new/exec/" + TASK_ID;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")) && !box(root).disabled, "the chat");
      await clearFromMenu(root);
      console.log(JSON.stringify({ clean: box(root).value }));
      render(null, root);
    """)
    assert out == {"clean": ""}
