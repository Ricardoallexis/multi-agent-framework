# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EJC-T01: the run thread as one conversation (reading position, folded reviews, free-text changes, quotes, failures).

The pure model and the components without hooks (``ThreadCard``) run in Node (skipped without it); the rest is read as source.
No server, no browser."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from tests.gui_text import ui_text

JS = STATIC_DIR / "js"
CSS = STATIC_DIR / "new-session.css"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

WALK = """
const flat = (v) => {
  const out = {text: [], classes: [], hrefs: []};
  const walk = (n) => {
    if (n === null || n === undefined || n === false || n === true) return;
    if (Array.isArray(n)) { n.forEach(walk); return; }
    if (typeof n !== "object") { out.text.push(String(n)); return; }
    const props = n.props || {};
    if (props.class) out.classes.push(props.class);
    if (typeof n.type === "function") { if (["ReadableValue", "FunctionContext"].includes(n.type.name)) walk(n.type(props)); return; }
    walk(props.children);
  };
  walk(v);
  return {text: out.text.join(" "), classes: out.classes.join(" ")};
};
"""


def node(imports: dict, body: str):
    lines = [f"import * as m{i} from {json.dumps(path.as_uri())};" for i, path in enumerate(imports)]
    result = subprocess.run([NODE, "--input-type=module", "-e", "\n".join(lines) + WALK + body], capture_output=True,
                            text=True, encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


MODEL = JS / "thread-model.js"
CARDS = JS / "thread-cards.js"
UI = JS / "i18n.js"
HUMAN = JS / "human-actions.js"


def source(name: str) -> str:
    return ui_text(JS / name)


def raw(name: str) -> str:
    return (JS / name).read_text(encoding="utf-8")


@needs_node
def test_composer_state_covers_active_disabled_and_followup_modes():
    result = node({MODEL: 0}, """
      const c = m0.composerState;
      console.log(JSON.stringify({
        off: c({policy: {enabled: false, reason: "off"}, error: null, status: "running"}),
        offWaiting: c({policy: {enabled: false}, error: null, status: "waiting_human"}),
        failed: c({policy: null, error: new Error("net"), status: "running"}),
        loading: c({policy: null, error: null, status: "running"}),
        ready: c({policy: {enabled: true}, error: null, status: "running"}),
        completed: c({policy: {enabled: true}, error: null, status: "completed"}),
        completedOff: c({policy: {enabled: false}, error: null, status: "completed"}),
        failedTerminal: c({policy: null, error: new Error("net"), status: "failed"}),
        cancelled: c({policy: null, error: null, status: "cancelled"}),
        rejected: c({policy: {enabled: false}, error: null, status: "rejected"}),
      }));
    """)
    assert result == {
        "off": "disabled", "offWaiting": "disabled", "failed": "error", "loading": "loading", "ready": "ready",
        "completed": "followup", "completedOff": "followup", "failedTerminal": "followup",
        "cancelled": "followup", "rejected": "followup",
    }


def test_inbox_stays_visible_when_off_and_reports_a_read_error():
    thread = raw("thread.js")
    assert 'if (shown === "hidden") return null;' not in thread
    assert 'if (shown === "disabled")' in thread
    assert 't("thread.inbox.policy.disabled_server")' in thread
    assert 'routeHref("apps")' in thread
    assert 't("thread.inbox.policy.error", { message: errorText(policyError) })' in thread
    assert "setPolicyError(error)" in thread and "enabled: false, reason: errorText" not in thread


@needs_node
def test_followup_draft_preserves_project_never_invents_office_and_consumes_once():
    result = node({MODEL: 0}, """
      const withProject = {kind: "launched", workflow_id: "weekly_menu", project_name: "  Kitchen  ", office_title: "Bakery"};
      const noProject = {kind: "launched", workflow_id: "weekly_menu"};
      const saved = m0.saveFollowUpDraft({
        fromRunId: "run-42",
        projectName: m0.followUpProjectName(withProject),
        followUpText: "  Add dessert options  ",
      });
      const first = m0.consumeFollowUpDraft();
      const second = m0.consumeFollowUpDraft();
      const blank = m0.saveFollowUpDraft({fromRunId: "run-42", projectName: "Kitchen", followUpText: "   "});
      console.log(JSON.stringify({
        projectWith: m0.followUpProjectName(withProject),
        projectWithout: m0.followUpProjectName(noProject),
        saved,
        first,
        second,
        blank,
        afterBlank: m0.consumeFollowUpDraft(),
      }));
    """)
    assert result["projectWith"] == "Kitchen"
    assert result["projectWithout"] == ""
    expected = {"fromRunId": "run-42", "projectName": "Kitchen", "followUpText": "Add dessert options"}
    assert result["saved"] == expected and result["first"] == expected
    assert "officeId" not in result["saved"]
    assert result["second"] is None and result["blank"] is None and result["afterBlank"] is None


def test_thread_composer_css_stays_sticky_and_responsive_in_centered_column():
    css = CSS.read_text(encoding="utf-8")
    assert "/* GUI5-T06:" in css
    block = css[css.index("/* GUI5-T06:"):]
    assert "position: sticky" in block and "bottom: 0" in block and "background: var(--bg)" in block
    shared = css[css.index(".ns-composer { position: sticky;"):]
    assert "background: var(--panel)" in shared and "min-height: var(--target)" in block
    assert "border: 1px solid var(--line-strong)" in shared and "border-radius: 16px" in shared
    assert "width: 44px; min-width: 44px; height: 44px" in css
    assert "border-radius: 50%" in css
    assert "scroll-margin-bottom:" in css and ".thread-composer" in block
    assert "100vw" not in block and not re.search(r"#[0-9a-fA-F]{3,6}\b", block)


def _rules_outside_media(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
    return re.findall(r"([^{}]+)\{([^{}]*)\}", css)


def _winning(rules, prop, box, parents):
    """Value of `prop` that wins for an element with the classes `box` inside `parents` (class selectors only)."""
    best = None
    for order, (selectors, body) in enumerate(rules):
        values = {key.strip(): value.strip() for key, value in
                  (part.split(":", 1) for part in body.split(";") if ":" in part)}
        if prop not in values:
            continue
        for selector in selectors.split(","):
            parts = selector.split()
            if not parts or not all(re.fullmatch(r"(\.[\w-]+)+", part) for part in parts):
                continue
            classes = [set(part.split(".")[1:]) for part in parts]
            if classes[-1] <= box and all(group <= parents for group in classes[:-1]):
                weight = (sum(len(group) for group in classes), order)
                if best is None or weight >= best[0]:
                    best = (weight, values[prop])
    return best and best[1]


def test_run_box_wins_the_same_border_and_radius_as_the_home_box():
    # GUI5-T12: the AVA-T05 `.thread-inbox` rule comes after `.ns-composer` with the same weight, so a run box
    # that only adds the class keeps the older border and radius. Every box at the foot of the thread wears the shape.
    rules = _rules_outside_media(CSS.read_text(encoding="utf-8"))
    run = ({"thread-inbox", "ns-composer"}, {"thread-composer"})
    home = ({"ns-composer"}, {"ns-welcome"})
    for prop in ("border", "border-radius", "background", "box-shadow"):
        assert _winning(rules, prop, *run) == _winning(rules, prop, *home), prop
    assert _winning(rules, "border", *run) == "1px solid var(--line-strong)"
    assert _winning(rules, "border-radius", *run) == "16px"
    sections = re.findall(r'<section class="(thread-inbox[^"]*)"', raw("thread.js"))
    assert len(sections) == 5 and all("ns-composer" in names.split() for names in sections), sections


@needs_node
def test_scroll_follows_only_a_reader_at_the_end():
    result = node({MODEL: 0}, """
      const entries = (n) => Array.from({length: n}, (_, i) => ({seq: i + 1, kind: "step", step_id: "s" + i}));
      const before = m0.tailKey(entries(3)), after = m0.tailKey(entries(4));
      console.log(JSON.stringify({
        atEnd: m0.isNearEnd({top: 920, height: 80, total: 1000}),
        nearEnd: m0.isNearEnd({top: 850, height: 80, total: 1000}),
        reading: m0.isNearEnd({top: 100, height: 80, total: 1000}),
        followNew: m0.shouldFollow(true, before, after),
        keepReader: m0.shouldFollow(false, before, after),
        sameTail: m0.shouldFollow(true, before, before),
      }));
    """)
    assert result == {"atEnd": True, "nearEnd": True, "reading": False, "followNew": True, "keepReader": False,
                      "sameTail": False}
    thread = raw("thread.js")
    assert "shouldFollow(following.current, before, tail)" in thread and "scrollIntoView" in thread
    assert 'addEventListener("scroll", onScroll, true)' in thread


@needs_node
def test_earlier_reviews_fold_and_the_current_stop_keeps_its_actions():
    result = node({MODEL: 0}, """
      const decision = {type: "review", actions: ["approve", "changes", "reject"]};
      const page = {status: "waiting_human", cursor: 6, entries: [
        {seq: 1, kind: "launched"}, {seq: 2, kind: "waiting", reason: "review", step_id: "draft", attempt: 1, decision},
        {seq: 3, kind: "user_message", message_id: "m1", text: "shorter"},
        {seq: 4, kind: "step", step_id: "draft", attempt: 2},
        {seq: 5, kind: "waiting", reason: "review", step_id: "draft", attempt: 2, decision}]};
      const state = m0.mergeThread(m0.createThread(), page);
      const groups = m0.groupThread(state.entries, state.status);
      console.log(JSON.stringify({
        types: groups.map((g) => g.type),
        folded: groups.filter((g) => g.type === "earlier").map((g) => g.entries.map((e) => e.attempt)),
        actions: state.entries.filter((e) => e.kind === "waiting").map((e) => m0.actionsFor(e, state.status)),
        later: m0.groupThread(state.entries, "running").filter((g) => g.type === "earlier").length,
      }));
    """)
    assert result["types"] == ["entry", "earlier", "entry", "entry", "entry"]
    assert result["folded"] == [[1]]
    assert result["actions"] == [[], ["approve", "changes", "reject"]]
    assert result["later"] == 2       # with nothing waiting, every earlier stop folds


@needs_node
def test_repeated_attempt_reviews_keep_order_and_distinct_labels():
    result = node({MODEL: 0, UI: 1}, """
      m1.setLanguage("en");
      const entries = [
        {seq: 1, kind: "waiting", reason: "review", attempt: 1, step_id: "draft"},
        {seq: 2, kind: "user_message", text: "Revise it"},
        {seq: 3, kind: "step", step_id: "draft"},
        {seq: 4, kind: "waiting", reason: "review", attempt: 1, step_id: "draft"},
        {seq: 5, kind: "user_message", text: "One more change"},
      ];
      const groups = m0.groupThread(entries, "running");
      console.log(JSON.stringify({types: groups.map((g) => g.type),
        seq: groups.flatMap((g) => g.type === "earlier" ? g.entries.map((e) => e.seq) : [g.entry.seq]),
        folds: groups.filter((g) => g.type === "earlier").map((g) => ({key: g.key, label: m0.earlierReviewLabel(g)})),
        messages: groups.filter((g) => g.type === "entry" && g.entry.kind === "user_message").map((g) => g.entry.seq)}));
    """)
    assert result["types"] == ["earlier", "entry", "entry", "earlier", "entry"]
    assert result["seq"] == [1, 2, 3, 4, 5] and result["messages"] == [2, 5]
    assert result["folds"] == [
        {"key": "earlier|1|waiting|draft|1||", "label": "Previous review · attempt 1 · event 1"},
        {"key": "earlier|4|waiting|draft|1||", "label": "Previous review · attempt 1 · event 4"},
    ]


@needs_node
def test_adjacent_reviews_without_an_attempt_keep_their_own_folds_and_labels():
    result = node({MODEL: 0, UI: 1}, """
      m1.setLanguage("en");
      const entries = [
        {seq: 1, kind: "waiting", reason: "review", step_id: "draft"},
        {seq: 2, kind: "waiting", reason: "review", attempt: null, step_id: "draft"},
        {seq: 3, kind: "step", step_id: "draft"},
      ];
      const groups = m0.groupThread(entries, "running");
      console.log(JSON.stringify({types: groups.map((g) => g.type),
        labels: groups.filter((g) => g.type === "earlier").map((g) => m0.earlierReviewLabel(g))}));
    """)
    assert result["types"] == ["earlier", "earlier", "entry"]      # adjacent reviews are not merged into one fold
    assert result["labels"] == ["Previous review · attempt — · event 1", "Previous review · attempt — · event 2"]
    assert "<summary>${earlierReviewLabel(item)}</summary>" in raw("thread.js")


@needs_node
def test_entries_sharing_a_seq_survive_and_a_terminal_run_keeps_its_closing_message():
    result = node({MODEL: 0}, """
      const first = m0.mergeThread(m0.createThread(), {status: "running", cursor: 4, entries: [
        {seq: 4, kind: "step", step_id: "a"}, {seq: 4, kind: "step", step_id: "b"}]});
      const overlap = m0.mergeThread(first, {status: "running", cursor: 4, entries: [{seq: 4, kind: "step", step_id: "b"}]});
      const failed = m0.mergeThread(overlap, {status: "failed", cursor: 4, entries: []});
      const given = m0.mergeThread(overlap, {status: "failed", cursor: 4, entries: [
        {seq: 4, kind: "final", status: "failed", text: "Run failed", error: "boom: step b"}]});
      console.log(JSON.stringify({
        same: overlap.entries.map((e) => e.step_id),
        closing: failed.entries.slice(-1).map((e) => [e.kind, e.status, e.error]),
        detail: given.entries.slice(-1).map((e) => e.error),
        finals: given.entries.filter((e) => e.kind === "final").length,
      }));
    """)
    assert result["same"] == ["a", "b"]
    assert result["closing"] == [["final", "failed", ""]]
    assert result["detail"] == ["boom: step b"] and result["finals"] == 1


@needs_node
def test_a_failed_function_step_ends_the_thread_with_its_detail():
    result = node({CARDS: 0, UI: 1}, """
      m1.setLanguage("en");
      const final = {seq: 9, kind: "final", status: "failed", text: "Run failed", error: "function_step_failed: bad input"};
      const wait = {seq: 8, kind: "waiting", reason: "function_failure", text: "Waiting: function_failure", step_id: "calc",
        code: "function_error", detail: "division by zero", decision: null};
      const card = (entry, status = "failed") => flat(m0.ThreadCard({entry, status, runId: "r1", token: "t", reviewView: null,
        busy: false, onAction() {}, mode: "simple"}));
      console.log(JSON.stringify({final: card(final), wait: card(wait)}));
    """)
    assert "The run failed." in result["final"]["text"] and "function_step_failed: bad input" in result["final"]["text"]
    assert "thread-failure" in result["final"]["classes"]
    wait = result["wait"]["text"]
    assert "A function step failed and is waiting for you." in wait and "Error code: function_error" in wait
    assert "division by zero" in wait


@needs_node
def test_function_review_shows_inputs_and_outputs_before_the_approval():
    result = node({CARDS: 0, UI: 1}, """
      m1.setLanguage("en");
      const entry = {seq: 5, kind: "waiting", reason: "function_review", text: "Waiting: function_review", step_id: "calc",
        inputs: {amount: "12"}, prior_outputs: {draft: {total: 7}}, decision: null};
      console.log(JSON.stringify(flat(m0.ThreadCard({entry, status: "running", runId: "r1", token: "t", reviewView: null,
        busy: false, onAction() {}, mode: "simple"}))));
    """)
    text = result["text"]
    assert "Run inputs" in text and "12" in text
    assert "Earlier outputs it will read" in text and "7" in text
    assert '"amount": "12"' in text and '"total": 7' in text and "Full JSON" in text
    spanish = (JS.parent / "i18n" / "es" / "thread.js").read_text(encoding="utf-8")
    assert "Aprobar permite que la función se ejecute una sola vez." in spanish
    assert 't("thread.function.approve_once")' in raw("thread-cards.js")


@needs_node
def test_no_mode_shows_the_model_call_counter():
    result = node({CARDS: 0, UI: 1}, """
      m1.setLanguage("en");
      const props = {artifact: {data: {answer: "hi"}}, counters: {model_calls: 2, max_model_calls: 9}, steps: ["draft"],
        earlier: null, loading: false, loadError: false, showEarlier() {}};
      console.log(JSON.stringify(["simple", "advanced", undefined].map((mode) => flat(m0.ReviewBody({...props, mode})).text)));
    """)
    for text in result:
        assert "Model calls" not in text and "2 of 9" not in text
    cards = raw("thread-cards.js")
    assert "thread.review.calls" not in cards and 'topic="thread.calls"' not in cards


@needs_node
def test_changes_with_free_text_alone_and_structured_comments_only_in_advanced():
    result = node({MODEL: 0}, """
      const c = [{target: "", kind: "fix", text: "", quote: ""}, {target: "title", kind: "add", text: " longer ", quote: ""}];
      console.log(JSON.stringify({
        free: m0.changesBody("  make it shorter ", [], {structured: false}),
        emptyOnly: m0.changesBody("", [c[0]], {structured: true}),
        nothing: m0.changesBody("", [], {structured: true}),
        simpleIgnores: m0.changesBody("ok", c, {structured: false}),
        advanced: m0.changesBody("ok", c, {structured: true}),
        advancedOnly: m0.changesBody("", [c[1]], {structured: true}),
        half: m0.changesBody("ok", [{target: "", kind: "fix", text: "x", quote: ""}], {structured: true}),
        quoteHalf: m0.changesBody("ok", [{target: "a", kind: "fix", text: "", quote: "q"}], {structured: true}),
        many: m0.changesBody("", Array.from({length: 40}, () => c[1]), {structured: true}).body.comments.length,
      }));
    """)
    assert result["free"] == {"body": {"feedback": "make it shorter"}}
    assert result["emptyOnly"] == result["nothing"] == {"error": "required"}
    assert result["simpleIgnores"] == {"body": {"feedback": "ok"}}
    comment = {"target": "title", "kind": "add", "text": "longer", "quote": None}
    assert result["advanced"] == {"body": {"feedback": "ok", "comments": [comment]}}
    assert result["advancedOnly"] == {"body": {"feedback": "", "comments": [comment]}}
    assert result["half"] == result["quoteHalf"] == {"error": "incomplete"}
    assert result["many"] == 40            # the client sets no limit on corrections


def test_structured_fields_are_advanced_only_in_both_views():
    cards, human = raw("thread-cards.js"), raw("human-actions.js")
    assert 'const structured = showRawOutput(mode);' in cards
    assert 'pending === "changes" && structured && html`<div class="thread-comments">' in cards
    assert "const structured = showRawOutput(currentMode());" in human
    assert "structured && comments.map" in human and "structured && html`<div class=\"action-item\">" in human
    assert "changesBody(feedback, comments, { structured })" in human


@needs_node
def test_quote_is_plain_text_in_front_of_the_message():
    result = node({MODEL: 0}, """
      console.log(JSON.stringify({
        one: m0.quoteInto("", "the <b>total</b>"),
        many: m0.quoteInto("fix it", "line one\\nline two"),
        empty: m0.quoteInto("keep", "   "),
        long: m0.quoteInto("", "x".repeat(5000)).length,
      }));
    """)
    assert result["one"] == "> the <b>total</b>\n\n"          # kept as text; nothing is interpreted
    assert result["many"] == "> line one\n> line two\n\nfix it"
    assert result["empty"] == "keep"
    assert result["long"] <= 1500 + len("> ") + 1 + 2          # the clipped text, its marker and the blank line
    cards = raw("thread-cards.js")
    assert 'helpFor("thread.feedback")' in cards and 't("thread.quote")' in cards and "onQuote(selected)" in cards
    assert "textarea, input, select" in cards                   # a selection inside a form field is not a quote


@needs_node
def test_model_limit_notice_uses_only_the_limit_of_the_run_detail():
    result = node({MODEL: 0, CARDS: 1, UI: 2}, """
      m2.setLanguage("en");
      const final = {seq: 9, kind: "final", status: "failed", text: "Run failed", error: "quota"};
      const draw = (limit, entry = final) => flat(m1.ThreadCard({entry, status: "failed", runId: "r", token: "t",
        reviewView: null, busy: false, onAction() {}, limit, mode: "simple"})).text;
      const base = {code: "limit_reached", resets_at: null, target: "m1"};
      console.log(JSON.stringify({
        none: m0.modelLimitNotice(null), other: m0.modelLimitNotice({code: "x", target: "m1"}),
        drawnNone: draw(null),
        suggested: draw({...base, suggestions: ["m2", "m3"]}),
        only: draw({...base, suggestions: []}),
        cost: draw({...base, suggestions: ["m2"], context_cost: "3k tokens"}),
        notFinal: draw({...base, suggestions: ["m2"]}, {seq: 3, kind: "step", step_id: "a"}),
      }));
    """)
    assert result["none"] is None and result["other"] is None
    assert "usage limit" not in result["drawnNone"] and "usage limit" not in result["notFinal"]
    assert "m1 has reached its usage limit. You can switch to m2." in result["suggested"]
    assert "m3" not in result["suggested"]
    assert "m1 has reached its usage limit." in result["only"] and "switch" not in result["only"]
    assert "Switch to m2; moving this context is estimated to cost 3k tokens." in result["cost"]
    cards = raw("thread-cards.js")
    assert "<button" not in cards[cards.index("const notice ="):cards.index("const notice =") + 200]   # it informs, never switches
    assert not re.search(r"fetch\(|apiGet|apiPost|document\.|window\.", raw("thread-model.js"))



def test_new_texts_exist_in_english_and_spanish_with_the_given_wording():
    en = (STATIC_DIR / "i18n" / "en" / "thread.js").read_text(encoding="utf-8")
    es = (STATIC_DIR / "i18n" / "es" / "thread.js").read_text(encoding="utf-8")
    for key, english, spanish in (
        ("thread.quote", "Quote", "Citar"),
        ("thread.earlier_reviews", "Earlier reviews", "Revisiones anteriores"),
        ("thread.failed", "The run failed.", "La ejecución falló."),
    ):
        assert f'"{key}": "{english}"' in en and f'"{key}": "{spanish}"' in es
    keys = lambda text: set(re.findall(r'^  "([\w.]+)":', text, re.M))
    assert keys(en) == keys(es)


def test_thread_disclosures_keep_a_visible_open_marker():
    block = CSS.read_text(encoding="utf-8").split("/* EJC-T01: thread */", 1)[1]
    # app.css already gives every summary a 44 px target and keeps the native marker; a flex summary would drop it.
    assert ".thread-json > summary" not in block and ".document-source > summary" not in block
    assert '.thread-earlier-reviews > summary::before { content: "\\25B8"' in block
    assert '.thread-earlier-reviews[open] > summary::before { content: "\\25BE"' in block
    assert ".thread-earlier-reviews > summary::-webkit-details-marker { display: none; }" in block


def test_no_executable_html_and_the_css_block_keeps_the_thread_inside_the_width():
    for name in ("thread.js", "thread-model.js", "thread-cards.js", "human-actions.js"):
        assert not re.search(r"innerHTML|dangerouslySetInnerHTML|eval\(|new Function\(|document\.write", raw(name)), name
    css = CSS.read_text(encoding="utf-8")
    assert css.count("/* EJC-T01: thread */") == 1
    block = css[css.index("/* EJC-T01: thread */"):]
    assert ".thread-msg-user" in block and ".thread-earlier-reviews" in block
    assert "width: min(100%, 46rem)" in block                        # review/table/decision cards and fallback fit the column
    assert "@media (max-width: 599.98px)" in block                  # the phone widths (360 and 390 px) use one column
    assert "100vw" not in block and not re.search(r"(?<!max-)width:\s*\d{3,}px", block)
    assert ".thread-list > .thread-card { width: 100%; }" in block
    assert ".thread-list > .thread-msg-agent { align-self: flex-start; width: fit-content; max-width: min(88%, 40rem); }" in block
    assert ".thread-list > .thread-msg-agent:has(.thread-review, .thread-decision, .tool-approval-preview, .thread-function, .usage-table-wrap, table, select, textarea) { width: min(100%, 46rem); max-width: 100%; }" in block
    assert ".thread-list > .thread-msg-user { align-self: flex-end; width: fit-content; max-width: min(85%, 38rem);" in block
    phone_block = block[block.index("@media (max-width: 599.98px)"):]
    assert ".thread-list > .thread-msg-agent { width: fit-content; max-width: 92%; }" in phone_block
    assert ".thread-list > .thread-msg-user { width: fit-content; max-width: 92%; }" in phone_block
    assert "max-width: 100%" in phone_block


def test_user_bubble_keeps_links_and_help_readable():
    """GUI5-T09: the person's bubble uses --accent-soft with --text on body, header, links, and help; popover keeps --text."""
    block = CSS.read_text(encoding="utf-8")
    block = block[block.index("/* EJC-T01: thread */"):]
    assert re.search(r"\.thread-list > \.thread-msg-user \{[^}]*background: var\(--accent-soft\);\s*color: var\(--text\);", block)
    assert ".thread-list > .thread-msg-user .thread-card-head strong { color: var(--text); }" in block
    assert re.search(r"\.thread-msg-user a,[^{]*\.thread-msg-user \.hint-text,[^{]*\.thread-msg-user \.help-toggle \{ color: var\(--text\); \}", block)
    assert ".thread-list > .thread-msg-user .help-more { color: var(--text); }" in block
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b", block)         # variables only


def test_quote_has_its_own_help_in_both_views():
    cards = raw("thread-cards.js")
    assert 'helpFor("thread.quote")' in cards and '<${Help} topic="thread.quote" compact=${true} />' in cards
    assert 'helpFor("thread.feedback")}\n    onMouseDown' not in cards
    assert "QuoteButton" in raw("human-actions.js")              # the same component, so the help id exists in both views
    assert '"thread.quote": {' in source("help-text.js") and '"help.thread.quote"' in (STATIC_DIR / "i18n" / "es" / "runs.js").read_text(encoding="utf-8")


@needs_node
def test_a_smooth_scroll_started_by_the_page_does_not_turn_following_off():
    result = node({MODEL: 0}, """
      const far = {top: 100, height: 80, total: 1000}, end = {top: 920, height: 80, total: 1000};
      console.log(JSON.stringify({
        during: m0.nextFollowing(true, 1700, 1000, far),     // inside the window: keep what we knew
        after: m0.nextFollowing(true, 1700, 1800, far),      // outside: the person really is above
        back: m0.nextFollowing(false, 0, 1800, end),
      }));
    """)
    assert result == {"during": True, "after": False, "back": True}
    thread = raw("thread.js")
    assert "guardUntil.current = Date.now()" in thread and "nextFollowing(following.current, guardUntil.current" in thread


@needs_node
def test_function_failure_offers_no_approve_anywhere():
    result = node({MODEL: 0}, """
      const entry = {kind: "waiting", reason: "function_failure", decision: {actions: ["changes", "reject"]}};
      console.log(JSON.stringify(m0.actionsFor(entry, "waiting_human")));
    """)
    assert result == ["changes", "reject"]
    human = raw("human-actions.js")
    branch = human[human.index('waiting.reason === "function_review" || waiting.reason === "function_failure"'):]
    branch = branch[:branch.index("} else if (waiting && view.pending_human)")]
    assert "${review && html`" in branch and branch.index("${review && html`") < branch.index('runPath(id, "approve")')


def test_model_limit_texts_in_both_languages():
    en = (STATIC_DIR / "i18n" / "en" / "thread.js").read_text(encoding="utf-8")
    es = (STATIC_DIR / "i18n" / "es" / "thread.js").read_text(encoding="utf-8")
    for key, english, spanish in (
        ("thread.model_limit", "{model} has reached its usage limit. Switch to {suggested_model}; moving this context is estimated to cost {context_cost}.",
         "Se alcanzó el límite de uso de {model}. Cambia a {suggested_model}; trasladar este contexto cuesta aproximadamente {context_cost}."),
        ("thread.model_limit_switch", "{model} has reached its usage limit. You can switch to {suggested_model}.",
         "Se alcanzó el límite de uso de {model}. Puedes cambiar a {suggested_model}."),
        ("thread.model_limit_only", "{model} has reached its usage limit.", "Se alcanzó el límite de uso de {model}."),
    ):
        assert f'"{key}": "{english}"' in en and f'"{key}": "{spanish}"' in es


@needs_node
def test_initial_user_message_deduplicates_across_overlapping_polls():
    result = node({MODEL: 0}, """
      const first = m0.mergeThread(m0.createThread(), {
        status: "running", cursor: 1,
        entries: [
          {seq: 1, kind: "user_message", message_id: "initial:r1:1", text: "Cats"},
          {seq: 1, kind: "launched", workflow_id: "social_post", has_request: true},
        ],
      });
      const firstAfter = m0.pollAfter(first);
      const overlap = m0.mergeThread(first, {
        status: "waiting_human", cursor: 3,
        entries: [
          {seq: 1, kind: "user_message", message_id: "initial:r1:1", text: "Cats"},
          {seq: 1, kind: "launched", workflow_id: "social_post", has_request: true},
          {seq: 2, kind: "step", step_id: "create", attempt: 1},
          {seq: 3, kind: "waiting", reason: "review", step_id: "create", attempt: 1,
            decision: {type: "review", actions: ["approve", "changes", "reject"]}},
        ],
      });
      const secondAfter = m0.pollAfter(overlap);
      const later = m0.mergeThread(overlap, {
        status: "running", cursor: 4,
        entries: [
          {seq: 3, kind: "waiting", reason: "review", step_id: "create", attempt: 1, decision: null},
          {seq: 4, kind: "user_message", message_id: "gui-follow", text: "Keep it brief"},
        ],
      });
      console.log(JSON.stringify({
        firstAfter,
        secondAfter,
        overlapKinds: overlap.entries.map((e) => e.kind),
        overlapIds: overlap.entries.map((e) => e.message_id || null),
        laterKinds: later.entries.map((e) => e.kind),
        laterIds: later.entries.map((e) => e.message_id || null),
      }));
    """)
    assert result["firstAfter"] == 0 and result["secondAfter"] == 2
    assert result["overlapKinds"] == ["user_message", "launched", "step", "waiting"]
    assert result["overlapIds"] == ["initial:r1:1", None, None, None]
    assert result["laterKinds"] == ["user_message", "launched", "step", "waiting", "user_message"]
    assert result["laterIds"] == ["initial:r1:1", None, None, None, "gui-follow"]


@needs_node
def test_run_thread_dom_renders_opposed_bubbles_waiting_review_and_active_box():
    from tests.test_gui9_launch import DOM_PRELUDE

    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    thread_uri = json.dumps((JS / "thread.js").as_uri())
    gui_mode_uri = json.dumps((JS / "gui-mode.js").as_uri())
    i18n_uri = json.dumps((JS / "i18n.js").as_uri())
    script = DOM_PRELUDE + f"""
      const {{ setCurrentMode }} = await import({gui_mode_uri});
      const {{ setLanguage }} = await import({i18n_uri});
      const {{ render, html }} = await import({preact});
      const {{ RunThread }} = await import({thread_uri});
      document.hidden = false;
      document.scrollingElement = {{ scrollTop: 0, clientHeight: 100, scrollHeight: 100 }};
      document.addEventListener = () => {{}};
      document.removeEventListener = () => {{}};
      document.getElementById = () => null;
      const reply = (payload, status = 200) => ({{ ok: status >= 200 && status < 300, status, json: async () => payload }});
      const page = {{
        status: "waiting_human",
        cursor: 3,
        stream_cursor: 3,
        steps: [{{ id: "create", state: "waiting_human" }}],
        entries: [
          {{
            seq: 1, kind: "user_message", message_id: "initial:run-1:1", message_kind: "initial",
            text: "Cats\\n\\n7 of 10 queries",
            inputs: {{ topic: "Cats", research_context: "7 of 10 queries" }},
          }},
          {{
            seq: 1, kind: "launched", workflow_id: "social_post", project_name: "Social check",
            conversation_title: "Social check", execution_mode: "auto", has_request: true,
          }},
          {{
            seq: 2, kind: "step", step_id: "create", step_title: "Writes the post.",
            text: "create completed", status: "completed", executor: {{ kind: "model", provider: "mock", model: "fixture" }},
          }},
          {{
            seq: 3, kind: "waiting", reason: "review", step_id: "create", attempt: 1,
            text: "Waiting: review",
            decision: {{ type: "review", step_id: "create", attempt: 1, actions: ["approve", "changes", "reject"] }},
          }},
        ],
      }};
      const runView = {{
        id: "run-1", workflow_id: "social_post", status: "waiting_human",
        waiting: {{ reason: "review", step_id: "create", attempt: 1 }},
        steps: [{{ id: "create", state: "waiting_human" }}],
        artifacts: [{{
          step_id: "create", attempt: 1,
          data: {{ items: [{{ channel: "Instagram", text: "Post draft" }}] }},
        }}],
      }};
      globalThis.fetch = async (path) => {{
        const value = String(path);
        if (value.startsWith("/gui/api/stream")) return reply({{}}, 400);
        if (value === "/gui/api/inbox/policy") return reply({{ enabled: true, reason: "" }});
        if (value.startsWith("/gui/api/threads/runs/")) return reply(page);
        if (value === "/gui/api/runs/run-1") return reply(runView);
        throw new Error("Unexpected fetch: " + value);
      }};
      setLanguage("en");
      setCurrentMode("simple");
      const root = document.createElement("div");
      location._hash = "#new/run/run-1";
      render(html`<${{RunThread}} token="fake" runId="run-1" />`, root);
      await waitUntil(() => allElements(root).some((n) => hasClass(n, "thread-decision")) &&
        allElements(root).some((n) => n.id === "thread-inbox-text" && !n.disabled), 5000, "waiting review thread");
      const cards = allElements(root).filter((n) => hasClass(n, "thread-card"));
      const userCards = cards.filter((n) => hasClass(n, "thread-msg-user"));
      const agentCards = cards.filter((n) => hasClass(n, "thread-msg-agent"));
      const reviewCard = agentCards.find((n) => allElements(n).some((c) => hasClass(c, "thread-review")));
      const simpleSummary = {{
        cardKinds: cards.map((n) => n.getAttribute("class")),
        userCount: userCards.length,
        agentCount: agentCards.length,
        userText: userCards[0]?.textContent || "",
        hasReviewProse: Boolean(reviewCard && allElements(reviewCard).some((c) => hasClass(c, "thread-final-prose"))),
        hasDecisionControls: Boolean(reviewCard && ["Approve", "Request changes", "Reject"]
          .every((label) => reviewCard.textContent.includes(label))),
        hasComposer: Boolean(allElements(root).find((n) => hasClass(n, "thread-composer"))),
        allText: root.textContent,
      }};
      render(null, root);

      setCurrentMode("advanced");
      render(html`<${{RunThread}} token="fake" runId="run-1" />`, root);
      await waitUntil(() => allElements(root).some((n) => hasClass(n, "thread-launched")), 5000, "advanced thread");
      const advancedText = root.textContent;
      const advancedHrefs = allElements(root).filter((n) => n.localName === "a").map((n) => n.getAttribute("href"));
      render(null, root);
      console.log(JSON.stringify({{ simpleSummary, advancedText, advancedHrefs }}));
    """
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert completed.returncode == 0, completed.stderr
    data = json.loads(completed.stdout)
    simple = data["simpleSummary"]
    assert simple["userCount"] == 1 and simple["agentCount"] == 2
    assert "thread-msg-user" in simple["cardKinds"][0]
    assert "You" in simple["userText"] and "Cats" in simple["userText"] and "7 of 10 queries" in simple["userText"]
    assert "topic" not in simple["userText"] and "research_context" not in simple["userText"]
    assert not any("thread-launched" in cls for cls in simple["cardKinds"])
    assert "Started Social check." not in simple["allText"]
    assert simple["hasReviewProse"] and simple["hasDecisionControls"] and simple["hasComposer"]
    assert "social_post" in data["advancedText"]
    assert "topic" in data["advancedText"] and "research_context" in data["advancedText"]
    assert "#runs/run-1" in data["advancedHrefs"]


def test_document_footer_integrates_into_final_bubble_with_contrast():
    """GUI5-T11: .document-card is styled as a compact bubble footer with --panel/--bg/--text contrast >= 4.5:1."""
    from test_gui2_components import contrast, rule, themes

    raw_block = CSS.read_text(encoding="utf-8").split("/* EJC-T01: thread */", 1)[1]
    block = re.sub(r"/\*.*?\*/", "", raw_block, flags=re.S)
    card = rule(block, ".document-card")
    assert "width: 100%" in card and "margin-top: 8px" in card and "padding: 0" in card and "border: 0" in card
    btn = rule(block, ".thread-final .document-actions .btn")
    assert "min-height: var(--target)" in btn
    assert "background: var(--panel)" in btn and "color: var(--text)" in btn
    hover = rule(block, ".thread-final .document-actions .btn:hover:not(:disabled)")
    assert "background: var(--line-strong)" in hover
    pre = rule(block, ".thread-final .document-text")
    assert "background: var(--bg)" in pre and "color: var(--text)" in pre
    assert "border: 1px solid var(--line)" in pre
    phone_block = block[block.index("@media (max-width: 599.98px)"):]
    assert "width: auto" in rule(phone_block, ".document-card .document-actions .btn")
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b", block)
    for theme, colours in themes().items():
        for bg in ("panel", "bg", "hover", "line-strong"):
            assert contrast(colours["text"], colours[bg]) >= 4.5, (theme, bg)


@needs_node
def test_completed_run_thread_mounts_document_inside_current_final_bubble_only():
    from tests.test_gui9_launch import DOM_PRELUDE

    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    thread_uri = json.dumps((JS / "thread.js").as_uri())
    gui_mode_uri = json.dumps((JS / "gui-mode.js").as_uri())
    i18n_uri = json.dumps((JS / "i18n.js").as_uri())
    script = DOM_PRELUDE + f"""
      const {{ setCurrentMode }} = await import({gui_mode_uri});
      const {{ setLanguage }} = await import({i18n_uri});
      const {{ render, html }} = await import({preact});
      const {{ RunThread }} = await import({thread_uri});
      document.hidden = false;
      document.scrollingElement = {{ scrollTop: 0, clientHeight: 100, scrollHeight: 100 }};
      document.addEventListener = () => {{}};
      document.removeEventListener = () => {{}};
      document.getElementById = () => null;
      const downloads = [];
      const origCreate = document.createElement.bind(document);
      document.createElement = (tag) => {{
        const el = origCreate(tag);
        if (tag === "a") el.click = () => downloads.push(el.download);
        return el;
      }};
      URL.createObjectURL = () => "blob:thread-doc";
      URL.revokeObjectURL = () => {{}};
      const reply = (payload, status = 200) => ({{ ok: status >= 200 && status < 300, status, json: async () => payload }});
      const page = {{
        status: "completed",
        cursor: 3,
        stream_cursor: 3,
        entries: [
          {{ seq: 1, kind: "launched", workflow_id: "weekly_menu", conversation_title: "Weekly menu" }},
          {{ seq: 2, kind: "final", status: "completed", text: "Run completed", output: "First pass" }},
          {{ seq: 3, kind: "final", status: "completed", text: "Run completed", output: "Final answer" }},
        ],
      }};
      globalThis.fetch = async (path) => {{
        const value = String(path);
        if (value.startsWith("/gui/api/stream")) return reply({{}}, 400);
        if (value === "/gui/api/inbox/policy") return reply({{ enabled: false, reason: "off" }});
        if (value.startsWith("/gui/api/threads/runs/")) return reply(page);
        if (value === "/gui/api/runs/run-2/document") return reply({{ filename: "menu.md", markdown: "# Weekly menu" }});
        throw new Error("Unexpected fetch: " + value);
      }};
      setLanguage("en");
      const root = document.createElement("div");
      location._hash = "#new/run/run-2";
      const out = {{}};
      for (const mode of ["simple", "advanced"]) {{
        downloads.length = 0;
        setCurrentMode(mode);
        render(html`<${{RunThread}} token="fake" runId="run-2" />`, root);
        await waitUntil(() => allElements(root).some((n) => hasClass(n, "document-source")), 5000, mode + " thread doc");
        const section = root.childNodes[0];
        const list = section.childNodes.find((n) => n.localName === "ol" && hasClass(n, "thread-list"));
        const after = section.childNodes.slice(section.childNodes.indexOf(list) + 1);
        const finals = allElements(list).filter((n) => n.localName === "li" && hasClass(n, "thread-final"));
        const save = allElements(finals[1]).find((n) => n.localName === "button" && n.textContent.includes("Save as Markdown"));
        save?.emit("click", {{ target: save, currentTarget: save }});
        out[mode] = {{
          outsideClasses: after.map((n) => n.getAttribute?.("class") || n.localName),
          outsideHasSaveOrSource: after.some((n) => n.textContent.includes("Save as Markdown") || n.textContent.includes("Document source")),
          oldHasDoc: allElements(finals[0]).some((n) => hasClass(n, "document-card")),
          currentHasSave: Boolean(save),
          currentHasSource: allElements(finals[1]).some((n) => n.localName === "details" && hasClass(n, "document-source")),
          sourceOpen: allElements(finals[1]).find((n) => n.localName === "details" && hasClass(n, "document-source"))?.hasAttribute("open"),
          downloads: [...downloads],
        }};
        render(null, root);
      }}
      console.log(JSON.stringify(out));
    """
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert completed.returncode == 0, completed.stderr
    data = json.loads(completed.stdout)
    for mode, expected_open in (("simple", False), ("advanced", True)):
        row = data[mode]
        assert row["outsideClasses"] == ["thread-end", "thread-composer"]
        assert row["outsideHasSaveOrSource"] is False
        assert row["oldHasDoc"] is False
        assert row["currentHasSave"] is True and row["currentHasSource"] is True
        assert row["sourceOpen"] is expected_open
        assert row["downloads"] == ["menu.md"]


@needs_node
def test_thread_card_mounts_the_document_only_when_asked():
    """GUI5-T11: ThreadCard mounts DocumentCard (and its GET /document) only when RunThread asks for the current final."""
    result = node({CARDS: 0}, """
      const docs = (v) => {
        let count = 0;
        const walk = (n) => {
          if (n === null || n === undefined || typeof n !== "object") return;
          if (Array.isArray(n)) { n.forEach(walk); return; }
          if (typeof n.type === "function" && n.type.name === "DocumentCard") count += 1;
          walk((n.props || {}).children);
        };
        walk(v);
        return count;
      };
      const entry = {seq: 4, kind: "final", status: "completed", text: "Run completed", output: "Done"};
      const props = {entry, status: "completed", runId: "r1", token: "t", reviewView: null, busy: false, onAction() {},
        mode: "simple"};
      console.log(JSON.stringify({
        byDefault: docs(m0.ThreadCard(props)),
        off: docs(m0.ThreadCard({...props, showDocument: false})),
        on: docs(m0.ThreadCard({...props, showDocument: true})),
        running: docs(m0.ThreadCard({...props, status: "running", showDocument: true})),
      }));
    """)
    assert result == {"byDefault": 0, "off": 0, "on": 1, "running": 0}
