# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T43: to stop an answer and go on is one conversation. The same app goes on in the same thread, with a line where an answer was
stopped or failed, and the lists have one row for it. A chat that goes on in another app keeps its block. The network and the clock
are fakes, except in the last part: the real page in Edge, the real GUI server and fake apps."""
from __future__ import annotations

import json
import re

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from test_orq_t71b import world  # noqa: F401  (the fixtures are used by name)
from test_orq_t73a_backend import agy, result, service_run, usage  # noqa: F401
from tests.test_chat_switch import switch_scene
from tests.test_chat_switch_flow import edge, envelope, person, prompts  # noqa: F401
from tests.test_gui5_t48 import MODEL, needs_node, run_node as run_model
from tests.test_gui5_t68 import live  # noqa: F401
from tests.test_gui5_t74 import SIZES, photo
from tests.test_gui5_t75 import folder_page, phone, review
from tests.test_sidebar_chat_links import A, B, C, launch, link, scene as sidebar_scene
from tests.test_ux_t08 import run_node
from tests.test_ux_t36 import GOES_ON

JS = STATIC_DIR / "js"
D = "gui-executor-" + "d" * 32
pytestmark = needs_node

APPS = ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli", "recipe:my-tool"]
LATER = "2026-12-11T09:00:00Z"               # after every link of these tests


# --- 1, 2: one row for each conversation --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("app", APPS)
@pytest.mark.parametrize("lang", ["en", "es"])
def test_one_stop_and_three_stops_are_one_row_in_the_three_lists_and_nothing_below_it(lang, app):
    chats = [{**launch(task_id, title, status="paused"), "executor_id": app}
             for task_id, title in ((A, "First"), (B, "Second"), (C, "Third"), (D, "Fourth"))]
    links = [link(A, B, 1), link(B, C, 2), link(C, D, 3)]
    for count in (2, 4):
        side = sidebar_scene(chats[:count], links[:count - 1], lang=lang)
        assert side["top"] == ["First"] and side["before"] == [] and side["toggles"] == [], count
        page = folder_page(chats[:count], links[:count - 1], lang=lang)
        assert page["top"] == ["First"] and page["under"] == [] and page["errors"] == [], count
        rows = phone(chats[:count], links[:count - 1])
        assert rows["top"] == ["First"] and rows["hrefs"] == ["#new/exec/" + chats[count - 1]["task_id"]], count


USES = [("working", {"status": "running", "state": "running"}, {}, True), ("in line", {"status": "ready", "state": "open"}, {}, True),
        ("waits", {"status": "paused", "state": "paused"}, {"old_wait": "waiting"}, True),
        ("used after", {"status": "submitted", "state": "submitted", "updated_at": LATER}, {"old_wait": None}, True),
        ("stopped", {"status": "paused", "state": "paused"}, {"old_wait": None}, False),
        ("no longer waits", {"status": "cancelled", "state": "cancelled", "updated_at": LATER}, {"old_wait": "stopped"}, False)]


@pytest.mark.parametrize("why, old, wait, kept", USES, ids=[use[0] for use in USES])
def test_an_earlier_chat_keeps_its_row_only_while_it_is_in_use(why, old, wait, kept):
    launches = [{**launch(A, "First"), **old}, launch(B, "Second")]
    links = [{**link(A, B, 1), **wait}]
    row = [["Before: First", "#new/exec/" + A]] if kept else []
    side = sidebar_scene(launches, links)
    assert side["top"] == ["First"] and [[item["text"], item["href"]] for item in side["before"]] == row
    page = folder_page(launches, links)
    assert page["top"] == ["First"] and page["under"] == row


def test_the_earlier_chat_that_is_open_has_its_row_and_the_others_do_not():
    chats = [launch(A, "First"), launch(B, "Second"), launch(C, "Third")]
    out = sidebar_scene(chats, [link(A, B, 1), link(B, C, 2)], lang="es", current=B)
    assert out["top"] == ["First"] and [(row["text"], row["current"]) for row in out["before"]] == [("Antes: Second", "page")]


def test_the_reviews_of_an_earlier_chat_stay_with_the_name_of_its_app():
    launches = [launch(A, "First"), launch(B, "Second"), review(A + "-review-1", A, 1)]
    out = sidebar_scene(launches, [link(A, B, 30)])
    assert [row["text"] for row in out["before"]] == ["Review · chat with Codex · Copilot · Complete"] and out["toggles"] == ["▸1 review"]


SEARCH = MODEL + r"""
  const p = await import(__PALETTE__);
  const find = (launches, links, query) => p.searchPalette(p.itemEntries(m.paletteRows(m.launchItems(launches, [], links)), "advanced", { recent: true, now: 0 }), query)
    .map((entry) => [entry.label, entry.route[1]]);
""".replace("__PALETTE__", json.dumps((JS / "command-palette-model.js").as_uri()))


def test_the_search_finds_one_row_by_the_words_of_any_of_its_chats_and_opens_the_newest():
    chats = [launch(A, "Price list"), launch(B, "Only the bread"), launch(C, "Sort them"), launch(D, "Another thing")]
    out = run_model(SEARCH + f"""
      const chats = {json.dumps(chats)}, links = {json.dumps([link(A, B, 1), link(B, C, 2)])};
      const reviewed = [...chats, {json.dumps(review(A + "-review-1", A, 1))}];
      const used = [{{ ...chats[0], status: "running", state: "running" }}, ...chats.slice(1)];
      console.log(JSON.stringify({{ each: ["price", "bread", "sort", "bread list sort", "another", "nowhere"].map((query) => find(chats, links, query)),
        all: find(chats, links, "").length, review: find(reviewed, links, "look at the work"), used: find(used, links, "price"),
        ring: find(chats.slice(0, 2), [links[0], {{ ...links[0], old_task_id: links[0].new_task_id, new_task_id: links[0].old_task_id }}], "price") }}));
    """)
    one = [["Price list", C]]
    assert out["each"] == [one, one, one, one, [["Another thing", D]], []] and out["all"] == 2
    assert out["review"] == [["Look at the work", A + "-review-1"]]                   # a review is still found by itself
    assert sorted(out["used"]) == [["Before: Price list", A], ["Price list", C]]      # an earlier chat in use has its own, told apart
    assert out["ring"] == [["Price list", A]]


# --- the rules of the page ------------------------------------------------------------------------------------------------------------

RULES = r"""
  const { chatThread, attemptEnds } = await import(__SWITCH__);
  const { setLanguage } = await import(__I18N__);
""".replace("__SWITCH__", json.dumps((JS / "chat-switch.js").as_uri())).replace("__I18N__", json.dumps((JS / "i18n.js").as_uri()))


def test_the_chats_of_one_thread_are_the_ones_of_the_same_app_and_the_rule_names_no_app():
    out = run_node(RULES + r"""
      const APPS = __APPS__;
      const link = (from, to, old = "x", next = old, mode = "full") => ({ old_task_id: from, new_task_id: to, mode, old_executor_id: old, new_executor_id: next });
      const read = (links, id, app) => { const found = chatThread(links, id, app);
        return [found.joined, [found.opening], found.older].map((list) => list.filter(Boolean).map((item) => item.old_task_id + item.new_task_id).join(" ")); };
      console.log(JSON.stringify({ each: APPS.map((app) => read([link("b", "c", app), link("a", "b", app)], "c")),
        other: read([link("b", "c", "x", "y"), link("a", "b")], "c"), back: read([link("c", "d", "y"), link("b", "c", "x", "y"), link("a", "b")], "d"),
        nothing: read([link("b", "c"), link("a", "b", "x", "x", "none")], "c"), fresh: read([link("a", "b", "x", "x", "none")], "b"),
        ring: read([link("b", "a"), link("a", "b")], "a"), ringOther: read([link("b", "a", "y", "x"), link("a", "b", "x", "y")], "a"),
        unknown: read([link("a", "b", null, null)], "b"), waits: [read([link("a", "b", "x", null)], "b", "x"), read([link("a", "b", "x", null)], "b", "y")],
        alone: read([], "a"), none: read(null, "a") }));
    """.replace("__APPS__", json.dumps(APPS)))
    assert out["each"] == [["ab bc", "", ""]] * len(APPS)
    assert out["other"] == ["", "bc", "ab"] and out["back"] == ["cd", "bc", "ab"]      # the other app opens the thread, with its block
    assert out["nothing"] == ["bc", "ab", ""] and out["fresh"] == ["", "ab", ""]       # what began from nothing says so, as before
    assert out["ring"] == ["ba", "", ""] and out["ringOther"] == ["", "ba", ""]
    assert out["unknown"] == ["", "ab", ""] and out["waits"] == [["ab", "", ""], ["", "ab", ""]]      # before it starts, the app is the chat's
    assert out["alone"] == out["none"] == ["", "", ""]
    source = (JS / "chat-switch.js").read_text(encoding="utf-8")
    rules = source[source.index("export function chatThread"):]                         # with all that draws the linked chats
    assert not re.search(r"claude|codex|copilot|antigravity|agy", rules, re.I)


ENDS = [("cancelled", {}, "Answer stopped", "Respuesta detenida"), ("failed", {}, "Answer failed", "La respuesta falló"),
        ("cancelled", {"failure_kind": "auth"}, "Answer failed", "La respuesta falló"),
        ("timeout", {}, "No answer · Ran out of time", "Sin respuesta · Se acabó el tiempo"),
        ("quota_exhausted", {}, "No answer · Usage limit reached", "Sin respuesta · Límite de uso alcanzado"),
        ("permission_blocked", {}, "No answer · Stopped to ask for a permission", "Sin respuesta · Se detuvo para pedir un permiso"),
        ("blocked_open_session", {}, "No answer · The session was already open", "Sin respuesta · La sesión ya estaba abierta"),
        ("submitted", {}, None, None), ("secret_review_required", {}, None, None), ("waiting_turn", {}, None, None), ("later_word", {}, None, None),
        ("", {}, None, None), ("cancelled", {"created_at": "no date"}, None, None),
        ("quota_exhausted", {"notes": ["not_started: quota under the pause floor"]}, None, None),
        ("failed", {"notes": ["launch_refused: quota_below_launch_floor"]}, None, None)]


def test_the_line_says_how_an_answer_ended_and_nothing_when_it_is_not_known():
    out = run_node(RULES + r"""
      const data = (outcome, extra) => ({ task: { state: "submitted", attempts: [{ seq: 1, attempt: 1, outcome, created_at: "2026-12-10T09:01:00Z", ...extra }] },
        turns: [{ by: "person", text: "x", at: "2026-12-10T09:00:00Z" }] });
      const said = {};
      for (const lang of ["en", "es"]) { setLanguage(lang); said[lang] = __ENDS__.map(([outcome, extra]) => attemptEnds(data(outcome, extra))[0]?.text ?? null); }
      console.log(JSON.stringify({ ...said, empty: [null, {}, { task: null }].map((value) => attemptEnds(value)) }));
    """.replace("__ENDS__", json.dumps([row[:2] for row in ENDS])))
    assert out["en"] == [row[2] for row in ENDS] and out["es"] == [row[3] for row in ENDS]
    assert out["empty"] == [[], [], []]
    assert not any(word in text for text in out["en"] + out["es"] if text for word in ("You ", "Detuviste"))     # the program may have been closed


def test_an_end_goes_in_its_place_by_its_date_whatever_the_number_of_the_attempt():
    out = run_node(RULES + r"""
      const at = (minute) => new Date(Date.UTC(2026, 11, 10, 9, minute)).toISOString();
      const said = (minute) => ({ by: "person", text: "x", at: at(minute) });
      const answer = (minute, attempt) => ({ by: "app", attempt, outcome: "submitted", summary: "y", at: at(minute) });
      const end = (minute, attempt, outcome = "cancelled") => ({ seq: minute, attempt, outcome, created_at: at(minute) });
      const places = (turns, attempts, state = "submitted", current = false) => attemptEnds({ task: { state, attempts }, turns }, current).map((item) => item.at);
      console.log(JSON.stringify({ same: places([said(0), answer(2, 1)], [end(1, 1), end(3, 1, "submitted")]),
        other: places([said(0), answer(2, 2)], [end(1, 1, "failed"), end(3, 2, "submitted")]),
        after: places([said(0), answer(1, 1)], [end(2, 1, "submitted"), end(5, 1)], "paused"),
        between: places([said(0), answer(1, 1), said(3), answer(6, 2)], [end(1, 1, "submitted"), end(4, 2), end(5, 2, "failed"), end(7, 2, "submitted")]),
        again: places([said(0), answer(9, 3)], [end(1, 1), end(2, 1), end(3, 2, "timeout"), end(4, 2, "timeout"), end(5, 3)]),
        skew: places([said(5)], [end(1, 1)], "paused"), old: places(undefined, [end(1, 1), end(2, 1, "submitted")]),
        // In the chat on the screen the line of its state tells the last one, until the app works again or answers.
        now: ["paused", "failed", "cancelled", "running", "ready", "submitted", "accepted"].map((state) => places([said(0)], [end(1, 1, "failed"), end(2, 1)], state, true).length) }));
    """)
    assert out["same"] == out["other"] == [1] and out["after"] == [2] and out["between"] == [3, 3]
    assert out["again"] == [1, 1, 1]                              # the same end for several tries in a row is said once
    assert out["skew"] == [1] and out["old"] == [1]
    assert out["now"] == [1, 1, 1, 2, 2, 2, 2]


# --- 3, 4, 5: one thread --------------------------------------------------------------------------------------------------------------

# A chat as the real server keeps it: a turn is a message or an answer that was delivered, and each attempt has its end and its date.
ONE_THREAD = GOES_ON + r"""
  FakeNode.prototype.focus = function () { document.activeElement = this; };
  const at = (minute) => iso(T0 + minute * 60000);
  const said = (text, minute = 0) => ({ by: "person", text, at: at(minute) });
  const answered = (summary, minute, attempt = 1) => ({ by: "app", attempt, outcome: "submitted", summary, at: at(minute) });
  const end = (outcome, minute, attempt = 1, extra = {}) => ({ seq: minute * 10 + attempt, attempt, outcome, created_at: at(minute), ...extra });
  const saved = (id, turns, attempts, { state = "paused", app = "codex_cli", model = "gpt-test" } = {}) => { names.set(id, turns[0].text);
    const last = turns.filter((turn) => turn.by === "app").at(-1);
    api.routes["GET " + launchOf(id)] = () => reply(statusOf(T0, { task_id: id, state, status: state, attempts, attempt: attempts.at(-1)?.attempt ?? 1 }, {
      turns, request: { ...REQUEST, title: turns[0].text, objective: turns[0].text, executor_id: app, model },
      latest_result: last ? { summary: last.summary, attempt: last.attempt, ref: "result://" + id + "/" + last.attempt } : null })); };
  const IDS = [TASK_ID, ...Array.from({ length: 9 }, (_, index) => "gui-executor-" + (index + 1).toString(16).repeat(32))];
  // `count` chats of the same app, each stopped, and the links between them.
  const stops = (count, extra = {}) => { IDS.slice(0, count).forEach((id, index) => { saved(id, [said("Message " + (index + 1))], [end("cancelled", 1)]);
      if (index) kept.unshift(linked(IDS[index - 1], id, { created_at: at(index), old_turns_count: 1, ...extra })); });
    return "#new/exec/" + IDS[count - 1]; };
  const drawn = (node) => { for (let item = node; item; item = item.parentNode) { if (item.hidden) return false;
      if (item.parentNode?.localName === "details" && item.localName !== "summary" && !item.parentNode.open) return false; } return true; };
  const wordsOf = (node) => node.childNodes.filter((child) => !hasClass(child, "sr-only")).map((child) => child.textContent).join("").trim();
  const kindOf = (node) => (hasClass(node, "ns-user") ? "you" : hasClass(node, "ns-answer-end") ? "end" : hasClass(node, "ns-round-note") ? "note"
    : hasClass(node, "ns-track") ? "track" : "app");
  const lines = (root) => allByClass(root, "ns-thread").flatMap((log) => allElements(log)).filter((node) => (hasClass(node, "ns-msg") || hasClass(node, "ns-round-note")) && drawn(node))
    .map((node) => [kindOf(node), wordsOf(node)]);
  const speakers = (root) => allByClass(root, "ns-speaker").map((node) => [node.textContent, node.getAttribute("data-app")]);
  const joined = (root) => byClass(root, "ns-joined");
  const steps = (root) => allByClass(root, "ns-joined-step").filter(drawn);
  const unfold = async (node) => { const details = allElements(node).find((item) => item.localName === "details");
    details.open = true; details.emit("toggle"); details.emit("Toggle"); await pause(60); return details; };
  const tag = (node, name) => allElements(node).filter((item) => item.localName === name);
  const readsOf = (path) => calls.filter((call) => call.method === "GET" && call.path === path).length;
  const show = async (hash, lang, ready, mode = "simple") => { const root = await reopen(hash, { lang, mode });
    await waitUntil(() => Boolean(byClass(root, "ns-thread")) && ready(root), 5000, "the conversation");
    await pause(150);
    return root; };
  const read = (count) => (root) => lines(root).filter(([kind]) => kind === "you").length === count;
"""


def thread_scene(steps: str) -> dict:
    return switch_scene(r"""
      api.routes["GET " + LINKS] = () => reply({ links: kept });
    """ + steps, before=ONE_THREAD)


@pytest.mark.parametrize("count", [2, 4])
@pytest.mark.parametrize("lang, stopped, now", [("en", "Answer stopped", "Stopped"), ("es", "Respuesta detenida", "Detenida")])
def test_after_one_and_three_stops_the_messages_are_one_thread_with_a_line_at_each_stop_and_the_same_after_a_reload(lang, stopped, now, count):
    out = thread_scene(r"""
      const address = stops(__COUNT__);
      const seen = [];
      for (let time = 0; time < 2; time += 1) {
        const root = await show(address, __LANG__, read(__COUNT__));
        seen.push({ lines: lines(root), blocks: ["ns-before", "ns-switch-mark", "ns-before-list"].map((name) => allByClass(root, name).length),
          heading: heading(root), inside: byClass(root, "ns-thread").childNodes.find((node) => node.nodeType === 1) === joined(root),
          quiet: joined(root).getAttribute("aria-live"), scrolls: allByClass(joined(root), "ns-msg").some((node) => node.getAttribute("tabindex") !== null) });
        render(null, root);
      }
      console.log(JSON.stringify({ seen, alerts: consoleProblems }));
    """.replace("__COUNT__", str(count)).replace("__LANG__", json.dumps(lang)))
    first, again = out["seen"]
    assert first == again and out["alerts"] == []
    before = [line for number in range(1, count) for line in (["you", f"Message {number}"], ["end", stopped])]
    assert first["lines"] == [*before, ["you", f"Message {count}"], ["track", now]]             # the earlier ones first, in order
    assert first["blocks"] == [0, 0, 0] and first["heading"] == "Message 1" and first["inside"] is True
    assert first["quiet"] == "off" and first["scrolls"] is False      # what is read again is not announced as new, and has no scroll of its own


@pytest.mark.parametrize("number", [1, 2], ids=["same number", "another number"])
@pytest.mark.parametrize("lang, outcome, line", [("en", "cancelled", "Answer stopped"), ("es", "failed", "La respuesta falló")])
def test_an_attempt_without_an_answer_is_drawn_before_the_one_that_answered_in_the_chat_on_the_screen_and_in_an_earlier_one(lang, outcome, line, number):
    out = thread_scene(r"""
      const turns = [said("Message 1"), answered("The first answer.", 3, __NUMBER__), said("One more thing", 4), answered("The second answer.", 9, __NUMBER__ + 1)];
      const attempts = [end(__OUTCOME__, 1), end("submitted", 3, __NUMBER__), end(__OUTCOME__, 5, __NUMBER__ + 1), end("submitted", 9, __NUMBER__ + 1)];
      saved(TASK_ID, turns, attempts, { state: "submitted" });
      let root = await show("#new/exec/" + TASK_ID, __LANG__, read(2));
      const now = lines(root);
      render(null, root);
      saved(TASK_ID, turns, attempts, { state: "accepted" });
      saved(ONE, [said("Message 2", 20)], [end("cancelled", 21)]);
      kept.unshift(linked(TASK_ID, ONE, { created_at: at(20) }));
      root = await show("#new/exec/" + ONE, __LANG__, read(3));
      console.log(JSON.stringify({ now, later: lines(root), speakers: speakers(joined(root)) }));
      render(null, root);
    """.replace("__NUMBER__", str(number)).replace("__OUTCOME__", json.dumps(outcome)).replace("__LANG__", json.dumps(lang)))
    whole = [["you", "Message 1"], ["end", line], ["app", "The first answer."], ["you", "One more thing"], ["end", line], ["app", "The second answer."]]
    assert [[kind, text if kind != "app" else text[:len("The second answer.")].strip()] for kind, text in out["now"]] \
        == [[kind, text[:len("The second answer.")]] for kind, text in whole]
    assert out["later"][:6] == whole and out["later"][6] == ["you", "Message 2"]
    assert out["speakers"] == [["Codex", "codex"]] * 2


@pytest.mark.parametrize("lang, received, part", [
    ("en", "Codex received only a summary of what came before.", "Codex received the previous chat, but not everything before it."),
    ("es", "Codex recibió solo un resumen de lo anterior.", "Codex recibió el chat anterior, pero no todo lo de antes.")])
def test_a_line_says_when_the_app_received_only_a_summary_or_a_part_and_nothing_when_it_received_it_all(lang, received, part):
    out = thread_scene(r"""
      const address = stops(3);
      const seen = [];
      for (const extra of [{ whole: true }, { whole: undefined }, { whole: false }, { mode: "summary", whole: null }]) {
        Object.assign(kept[0], extra);
        const root = await show(address, __LANG__, read(3));
        seen.push(lines(root).filter(([kind]) => kind === "note").map(([, text]) => text));
        render(null, root);
      }
      console.log(JSON.stringify({ seen }));
    """.replace("__LANG__", json.dumps(lang)))
    assert out["seen"] == [[], [], [part], [received]]


@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("lang, see, old", [("en", "See what was sent", "See the previous chat"), ("es", "Ver lo que se envió", "Ver el chat anterior")])
def test_what_was_sent_and_the_earlier_chat_are_at_hand_folded_and_read_nothing_until_they_open(lang, see, old, mode):
    out = thread_scene(r"""
      const address = stops(3);
      const sent = (id) => launchOf(id) + "/sent-context";
      for (const id of IDS.slice(1, 3)) api.routes["GET " + sent(id)] = () => reply({ text: "Everything up to " + names.get(id) });
      const root = await show(address, __LANG__, read(3), __MODE__);
      const sheets = steps(root).map((step) => tag(step, "details")[0]);
      const closed = { open: sheets.map((node) => Boolean(node.open)), names: sheets.map((node) => tag(node, "summary")[0].textContent.trim()),
        reads: IDS.slice(1, 3).map((id) => readsOf(sent(id))) };
      const step = steps(root)[0];
      const summary = tag(step, "summary")[0];
      summary.focus?.();
      const from = document.activeElement;
      await unfold(step);
      const button = tag(step, "button").find((node) => node.textContent === __SEE__);
      const anchor = tag(step, "a")[0];
      const opened = { focus: document.activeElement === from, link: [anchor.textContent, anchor.getAttribute("href")], reads: readsOf(sent(IDS[1])),
        facts: allByClass(step, "ns-switch-mark-facts").length };
      click(button);
      await waitUntil(() => step.textContent.includes("Everything up to"), 5000, "the text");
      const region = allByClass(step, "ns-switch-sent")[0];
      const ids = allByClass(root, "ns-switch-sent").map((node) => node.id || node.getAttribute("id"));
      console.log(JSON.stringify({ closed, opened, sent: region.textContent, controls: button.getAttribute("aria-controls") === (region.id || region.getAttribute("id")),
        unique: new Set(ids).size === ids.length, other: readsOf(sent(IDS[2])), first: "#new/exec/" + IDS[0] }));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)).replace("__SEE__", json.dumps(see)).replace("__MODE__", json.dumps(mode)))
    name = "What Codex received" if lang == "en" else "Qué recibió Codex"
    assert out["closed"] == {"open": [False, False], "names": [name, name], "reads": [0, 0]}
    assert out["opened"] == {"focus": True, "link": [old, out["first"]], "reads": 0, "facts": int(mode == "advanced")}
    assert out["sent"] == "Everything up to Message 2" and out["controls"] is True and out["unique"] is True and out["other"] == 0


@pytest.mark.parametrize("wait, words", [("stopped", "The previous chat stopped waiting for its quota."),
                                         ("waiting", "The previous chat is still waiting for its quota."), (None, None)])
def test_the_wait_of_the_earlier_chat_is_told_in_the_same_thread(wait, words):
    out = thread_scene(r"""
      const address = stops(2, { old_wait: __WAIT__ });
      saved(TASK_ID, [said("Message 1")], [end("quota_exhausted", 1)]);
      const root = await show(address, "en", read(2));
      console.log(JSON.stringify({ lines: lines(root) }));
      render(null, root);
    """.replace("__WAIT__", json.dumps(wait)))
    assert out["lines"][:2] == [["you", "Message 1"], ["end", "No answer · Usage limit reached"]]
    assert [text for kind, text in out["lines"] if kind == "note"] == ([words] if words else [])


@pytest.mark.parametrize("lang, notice, retry", [("en", "The previous chat could not be read.", "Read the chat again"),
                                                 ("es", "No se pudo leer el chat anterior.", "Volver a leer el chat")])
def test_an_earlier_chat_that_cannot_be_read_says_so_and_is_read_again_without_losing_the_focus(lang, notice, retry):
    out = thread_scene(r"""
      const address = stops(3);
      const good = api.routes["GET " + launchOf(ONE)];
      let tries = 0;
      api.routes["GET " + launchOf(ONE)] = () => { tries += 1; return tries < 3 ? refuse(500, "broken") : good(); };
      const root = await show(address, __LANG__, (node) => allByClass(node, "ns-before-failed").length === 1);
      const button = () => tag(joined(root), "button").find((node) => node.textContent === __RETRY__);
      const notice = () => allByClass(root, "ns-before-failed").map((node) => [node.textContent, node.getAttribute("role")]);
      const seen = { first: { notice: notice(), lines: lines(root) } };
      button().focus();
      click(button()); click(button());
      await waitUntil(() => tries === 2 && notice()[0][0] === __NOTICE__, 5000, "the second try");
      await pause(60);
      seen.second = { notice: notice(), tries, focus: document.activeElement === button() };
      click(button());
      await waitUntil(() => lines(root).some(([, text]) => text === "Message 2"), 5000, "the chat");
      await pause(60);
      const group = allByClass(joined(root), "ns-joined-chat")[1];
      console.log(JSON.stringify({ ...seen, third: { notice: notice(), lines: lines(root), focus: document.activeElement === group, tab: group.getAttribute("tabindex") } }));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)).replace("__RETRY__", json.dumps(retry)).replace("__NOTICE__", json.dumps(notice)))
    stopped = "Answer stopped" if lang == "en" else "Respuesta detenida"
    around = [["you", "Message 1"], ["end", stopped]]
    assert out["first"]["notice"] == [[notice, "status"]] and out["first"]["lines"][:3] == [*around, ["you", "Message 3"]]
    assert out["second"] == {"notice": [[notice, "status"]], "tries": 2, "focus": True}
    assert out["third"]["notice"] == [] and out["third"]["lines"][:5] == [*around, ["you", "Message 2"], ["end", stopped], ["you", "Message 3"]]
    assert out["third"]["focus"] is True and out["third"]["tab"] == "-1"


@pytest.mark.parametrize("lang, see, hide", [("en", "See earlier messages", "Hide earlier messages"),
                                             ("es", "Ver mensajes anteriores", "Ocultar mensajes anteriores")])
def test_in_a_long_chain_the_oldest_chats_wait_behind_a_button_that_keeps_the_focus(lang, see, hide):
    out = thread_scene(r"""
      const address = stops(9);
      const root = await show(address, __LANG__, read(6));
      const button = () => tag(joined(root), "button").find((node) => [__SEE__, __HIDE__].includes(node.textContent));
      const state = () => ({ text: button().textContent, open: button().getAttribute("aria-expanded"), focus: document.activeElement === button(),
        messages: lines(root).filter(([kind]) => kind === "you").map(([, text]) => Number(text.split(" ")[1])), reads: IDS.slice(0, 8).map((id) => readsOf(launchOf(id))) });
      button().focus();
      const node = button();
      const seen = [state()];
      click(button());
      await waitUntil(() => read(9)(root), 5000, "the oldest ones");
      seen.push(state());
      click(button());
      await pause(60);
      seen.push(state());
      const region = allElements(joined(root)).find((item) => (item.id || item.getAttribute?.("id")) === button().getAttribute("aria-controls"));
      console.log(JSON.stringify({ seen, same: node === button(), region: Boolean(region), first: joined(root).childNodes.filter((item) => item.nodeType === 1)[0].contains?.(node) ?? null }));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)).replace("__SEE__", json.dumps(see)).replace("__HIDE__", json.dumps(hide)))
    closed, opened, again = out["seen"]
    assert closed == {"text": see, "open": "false", "focus": True, "messages": [4, 5, 6, 7, 8, 9], "reads": [0, 0, 0, 1, 1, 1, 1, 1]}
    assert opened == {"text": hide, "open": "true", "focus": True, "messages": list(range(1, 10)), "reads": [1] * 8}
    assert again == {**closed, "reads": [1] * 8} and out["same"] is True and out["region"] is True


def test_a_chat_that_came_from_another_app_keeps_its_block_above_the_thread_of_the_app_that_goes_on():
    out = thread_scene(r"""
      const address = stops(3);
      saved(TASK_ID, [said("Message 1"), answered("I began.", 1)], [end("submitted", 1)], { state: "submitted", app: "claude_cli" });
      Object.assign(kept.at(-1), { old_executor_id: "claude_cli", mode: "summary", old_turns_count: 2 });
      const root = await show(address, "en", read(2));
      await waitUntil(() => Boolean(byClass(root, "ns-switch-mark")), 5000, "the mark");
      const blocks = folds(root);
      const order = allElements(root).filter((node) => ["ns-before", "ns-switch-mark", "ns-msg"].some((name) => hasClass(node, name)))
        .map((node) => (hasClass(node, "ns-before") ? "block" : hasClass(node, "ns-switch-mark") ? "mark" : wordsOf(node)));
      console.log(JSON.stringify({ blocks, order, mark: byClass(root, "ns-switch-mark-title").textContent, heading: heading(root), old: "#new/exec/" + TASK_ID }));
      render(null, root);
    """)
    assert out["blocks"] == [{"open": False, "said": [], "old": out["old"]}]
    assert out["order"][:4] == ["block", "mark", "Message 2", "Message 3"] and out["heading"] == "Message 1"
    assert out["mark"] == "Now Codex continues · received a summary"


def test_an_answer_stopped_before_the_change_of_app_is_told_in_the_block_of_that_chat():
    out = thread_scene(r"""
      const address = stops(2, { old_executor_id: "claude_cli" });
      const root = await show(address, "en", (node) => folds(node).length === 1);
      await unfold(byClass(root, "ns-before"));
      await waitUntil(() => allByClass(root, "ns-answer-end").length === 1, 5000, "the line");
      const block = byClass(root, "ns-before-list");
      console.log(JSON.stringify({ said: allElements(block).filter((node) => hasClass(node, "ns-msg") || hasClass(node, "ns-round-note")).map((node) => [kindOf(node), wordsOf(node)]),
        joined: Boolean(joined(root)) }));
      render(null, root);
    """)
    assert out == {"said": [["you", "Message 1"], ["end", "Answer stopped"]], "joined": False}


def test_the_whole_way_a_person_stops_goes_on_and_sees_one_thread_at_once():
    out = thread_scene(r"""
      onContext(() => reply(contextOf({ state: "paused", previous_chat_max: 24000 })), "codex_cli", "gpt-test");
      saved(TASK_ID, [said("Message 1")], [end("cancelled", 1)]);
      api.routes["POST /gui/api/executors/launch"] = (body) => { const id = "gui-executor-" + body.launch_ref;
        saved(id, [said(body.task, 5)], [], { state: "running" });
        kept.unshift(linked(body.previous_chat.task_id, id, { mode: body.previous_chat.mode, new_executor_id: null, started: false, created_at: at(5) }));
        return reply({ task_id: id, status: { task: { state: "running" } } }, 202); };
      const root = await show("#new/exec/" + TASK_ID, "en", read(1));
      const alone = lines(root);
      await sendNext(root, "Message 2");
      await waitUntil(() => location.hash !== "#new/exec/" + TASK_ID && read(2)(root), 5000, "one thread");
      await pause(150);
      const seen = { alone, lines: lines(root), blocks: allByClass(root, "ns-before").length, sent: launches().at(-1).body.previous_chat.mode };
      render(null, root);
      const later = await show(location.hash, "en", read(2));        // its app has not started: the page knows it by the chat itself
      console.log(JSON.stringify({ ...seen, later: lines(later).slice(0, 3), laterBlocks: allByClass(later, "ns-before").length }));
      render(null, later);
    """)
    assert out["alone"] == [["you", "Message 1"], ["track", "Stopped"]]
    assert out["lines"][:3] == out["later"] == [["you", "Message 1"], ["end", "Answer stopped"], ["you", "Message 2"]]
    assert out["lines"][3][0] == "track" and out["blocks"] == out["laterBlocks"] == 0 and out["sent"] == "full"


# --- the words ------------------------------------------------------------------------------------------------------------------------

def test_the_help_of_the_linked_chats_is_true_when_the_same_app_goes_on():
    out = run_node(r"""
      const { setLanguage } = await import(__I18N__);
      const { localizedHelp } = await import(__HELP__);
      const said = {};
      for (const lang of ["en", "es"]) { setLanguage(lang); said[lang] = localizedHelp("chat.switch_history"); }
      console.log(JSON.stringify(said));
    """.replace("__I18N__", json.dumps((JS / "i18n.js").as_uri())).replace("__HELP__", json.dumps((JS / "help-text.js").as_uri())))
    for lang, same, wrong in (("en", "same app", "new app"), ("es", "misma app", "app nueva")):
        words = " ".join([out[lang]["hint"], *out[lang]["more"]])
        assert same in words and wrong not in words, words
    assert len(out["en"]["more"]) == len(out["es"]["more"])


# --- whole, in Edge --------------------------------------------------------------------------------------------------------------------

SAID = ["Write a price list for a bakery with all the breads of the week", "Only the rye bread, please",
        "Add the price of each one", "Now sort them by price"]
STOP = ".ns-stop-round > .ns-send"
WORDS = {"en": {"stopped": "Answer stopped", "failed": "Answer failed", "now": "Stopped", "received": "What Antigravity received",
                "see": "See what was sent", "old": "See the previous chat"},
         "es": {"stopped": "Respuesta detenida", "failed": "La respuesta falló", "now": "Detenida", "received": "Qué recibió Antigravity",
                "see": "Ver lo que se envió", "old": "Ver el chat anterior"}}
# The conversation in the order a screen reader finds it: messages, answers and lines, only what is drawn.
READ = r"""[...document.querySelectorAll(".ns-thread .ns-msg, .ns-thread .ns-round-note")].filter(person.shown)
  .map((node) => [node.matches(".ns-user") ? "you" : node.matches(".ns-answer-end") ? "end" : node.matches(".ns-track") ? "track"
    : node.matches(".ns-round-note") ? "note" : "app", person.words(node)])"""
FITS = r"""(() => { const box = (node) => node.getBoundingClientRect(); const list = [...document.querySelectorAll(".ns-joined *")].filter(person.shown);
  const press = list.filter((node) => node.matches("summary, button, a.btn"));
  return { overflow: Math.max(0, document.documentElement.scrollWidth - innerWidth), out: list.filter((node) => box(node).left < -.5 || box(node).right > innerWidth + .5).length,
    small: press.map((node) => [node.innerText, box(node).width, box(node).height]).filter(([, wide, high]) => wide < 44 || high < 44),
    boxes: list.filter((node) => node.matches(".ns-msg, .ns-round-note, .ns-joined-chat") && ["auto", "scroll"].includes(getComputedStyle(node).overflowY)).length }; })()"""
NEWEST = r"""(() => { const last = [...document.querySelectorAll(".ns-thread > .ns-user")].at(-1).getBoundingClientRect();
  const under = Math.max(0, ...[...document.querySelectorAll(".topbar, .ns-reading")].filter(person.shown).map((node) => node.getBoundingClientRect().bottom));
  return last.top >= under - .5 && last.bottom <= document.querySelector(".ns-composer").getBoundingClientRect().top + .5; })()"""
ROWS = "person.all('.side-item, .side-child-link').filter((text) => /bakery|rye|price/.test(text))"


def begin(server, person, lang):  # noqa: F811
    """A person with Antigravity chosen in an empty chat."""
    page = person(server, lang)
    page.get("location.hash = '#new'")
    page.press("#ns-executor-trigger")
    page.press('[data-executor="antigravity_cli"]')
    page.press('input[data-kind="model"][data-value="gemini-4-hydrogen"]')
    page.press("#ns-executor-trigger")
    page.until("!person.shown(document.querySelector('#ns-executor-popover'))")
    return page


def say(page, text: str) -> str:
    """Writes the next message of the box; returns the id of the chat it opens."""
    before = page.get("location.hash")
    page.write("#ns-composer-input", text)
    page.enter()
    return page.until(f"location.hash.startsWith('#new/exec/') && location.hash !== {json.dumps(before)} && location.hash.split('/').pop()")


def stop(page, now: str):
    page.press(STOP)
    page.press(".ns-stop-confirm .btn")
    page.until("!document.querySelector('.ns-stop-round') && !document.querySelector('#ns-composer-input').disabled")
    page.until(f"(person.text('.ns-track') || '').startsWith({json.dumps(now)})")


@needs_edge
@pytest.mark.parametrize("lang, stops", [("en", 1), ("es", 3)])
def test_a_person_stops_an_answer_goes_on_and_has_one_conversation(agy, live, person, tmp_path, lang, stops):  # noqa: F811
    server, words = live(), WORDS[lang]
    hold = tmp_path / "hold"
    server.hold(hold)                                     # the app works until the person stops it
    page = begin(server, person, lang)
    said = SAID[:stops + 1]
    chats = []
    for number, text in enumerate(said):
        if number == stops:
            hold.unlink()                                 # the last one ends by itself
        chats.append(say(page, text))
        if number < stops:
            stop(page, words["now"])
    expected = [line for text in said[:-1] for line in (["you", text], ["end", words["stopped"]])] + [["you", said[-1]]]

    def one_conversation():
        page.until("person.shown(document.querySelector('.ns-thread > .ns-executor-response'))")
        page.until(f"document.querySelectorAll('.ns-joined .ns-answer-end').length === {stops}")
        lines = page.get(READ)
        assert lines[:-1] == expected and lines[-1][0] == "app", lines
        assert page.get("document.querySelectorAll('.ns-before, .ns-switch-mark').length") == 0
        assert page.get("document.querySelector('.ns-title[title]').innerText.trim()").startswith(said[0][:40])
        # The end of the conversation is what is on the screen: what came before is above it.
        page.until(NEWEST)
        rows = page.until(f"(() => {{ const found = {ROWS}; return found.length && !found.some((text) => /Trabajando|Running|Working/.test(text)) ? found : null; }})()")
        assert len(rows) == 1 and "Write a price list" in rows[0], rows

    one_conversation()
    told = envelope(prompts(agy, "antigravity_cli")[-1])
    assert said[-1] in told["objective"] and all(text in str(told["previous_chat"]) for text in said[:-1])      # what is sent did not change
    for width, height in SIZES:                           # it opens at the newest message, with what came before above it
        page.look(width, height, "light")
        page.get("location.reload()")
        page.until(f"innerWidth === {width} && document.querySelectorAll('.ns-joined .ns-answer-end').length === {stops} && person.shown(document.querySelector('.ns-thread > .ns-executor-response'))")
        page.until(NEWEST)
        photo(page, tmp_path, f"opened-{lang}-{width}")
    page.look(1280, 800, "light")
    one_conversation()

    # With the keyboard: the fold opens, the focus stays, and what was sent is there.
    fold = "[...document.querySelectorAll('.ns-joined-step summary')].at(-1)"
    assert page.get(f"person.words({fold})") == words["received"]
    page.get(f"{fold}.focus()")
    page.enter()
    page.until(f"{fold}.parentElement.open")
    assert page.get(f"document.activeElement === {fold}") is True
    step = "[...document.querySelectorAll('.ns-joined-step')].at(-1)"
    assert page.get(f"{step}.querySelector('a.btn').innerText.trim() + ' ' + {step}.querySelector('a.btn').hash") == f"{words['old']} #new/exec/{chats[-2]}"
    page.until(f"person.press([...{step}.querySelectorAll('button')].find((node) => node.innerText.trim() === {json.dumps(words['see'])}))")
    assert said[-2] in page.until(f"person.shown({step}.querySelector('.ns-switch-sent')) && {step}.querySelector('.ns-switch-sent').textContent")

    for width, height in SIZES:
        for scheme in ("light", "dark"):
            page.look(width, height, scheme)
            page.until(f"innerWidth === {width} && !document.getAnimations().some((item) => item instanceof CSSTransition)")
            page.get("document.querySelector('.ns-joined').scrollIntoView({ block: 'start', behavior: 'instant' })")
            photo(page, tmp_path, f"thread-{lang}-{width}-{scheme}")
            assert page.get(FITS) == {"overflow": 0, "out": 0, "small": [], "boxes": 0}, (width, scheme)
    page.look(1280, 800, "light")

    # The earlier chat is still there: while it is open it has its row, and the search finds the conversation by its words.
    page.get("location.hash = " + json.dumps("#new/exec/" + chats[0]))
    page.until("person.shown(document.querySelector('.ns-continued'))")
    assert len(page.until(f"(() => {{ const found = {ROWS}; return found.length === 2 && found; }})()")) == 2
    page.get("location.hash = " + json.dumps("#new/exec/" + chats[-1]))
    page.until(f"{ROWS}.length === 1")
    page.get("document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true }))")
    page.until("person.shown(document.querySelector('.palette input'))")
    page.write(".palette input", "bakery")
    found = page.until("(() => { const rows = person.all('.palette-option .palette-label'); return rows.length && rows.length < 3 && rows; })()")
    assert len(found) == 1 and found[0].startswith("Write a price list"), found
    assert page.problems() == []


@needs_edge
@pytest.mark.parametrize("lang, end, other", [("en", "stopped", False), ("es", "stopped", True), ("en", "failed", True), ("es", "failed", False)])
def test_an_answer_that_did_not_come_is_before_the_one_that_came_in_the_same_chat(agy, live, person, tmp_path, lang, end, other):  # noqa: F811
    server, words = live(), WORDS[lang]
    hold = tmp_path / "hold"
    if end == "stopped":
        server.hold(hold)
    else:
        agy.fake_agy.set(usage={"stdout": usage(100)}, run={"stdout": ["not an answer\n"], "exit_code": 3})
    page = begin(server, person, lang)
    chat = say(page, SAID[0])
    if end == "stopped":
        stop(page, words["now"])
        hold.unlink()
    else:
        page.until("!document.querySelector('.ns-stop-round') && person.shown(document.querySelector('.ns-track')) && !document.querySelector('#ns-composer-input').disabled")
        agy.fake_agy.set(usage={"stdout": usage(100)}, run=service_run(result("ready")))
    services = agy.services
    if other:                                             # a job whose files changed meanwhile goes on with another number
        with services.tasks.store.db.connect() as conn:
            conn.execute("UPDATE tasks SET snapshot_epoch_pending=1 WHERE id=?", (chat,))
            conn.commit()
    services.executors.run_task(chat, "antigravity_cli", model="gemini-4-hydrogen-high", actor=services.tasks.get_task(chat)["assignee"] or None, wait=True)
    attempts = services.executors.status(chat)["task"]["attempts"]
    assert [item["outcome"] for item in attempts] == ["cancelled" if end == "stopped" else "failed", "submitted"], attempts
    assert (attempts[0]["attempt"] == attempts[1]["attempt"]) is not other
    page.get("location.reload()")
    page.until("person.shown(document.querySelector('.ns-thread > .ns-executor-response'))")
    lines = page.get(READ)
    assert lines[:2] == [["you", SAID[0]], ["end", words[end]]] and [kind for kind, _ in lines[2:]] == ["app"], lines
    page.look(390, 844, "light")
    page.until("innerWidth === 390")
    photo(page, tmp_path, f"same-chat-{lang}-{end}")
    assert page.get("document.documentElement.scrollWidth - innerWidth") <= 0
    assert page.problems() == []
