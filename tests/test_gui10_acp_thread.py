# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ACP-T04: the live thread of a Codex ACP conversation (#new/acp/<id>).

The pure model runs in Node (skipped without it); the components are read as source. No server, no browser, no real agent."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from edge_gate import EDGE, needs_edge
from multiagent.gui import STATIC_DIR

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
ENGLISH = ["--import", "data:text/javascript,Object.defineProperty(globalThis,'navigator',{value:{language:'en-US'},configurable:true})"]


def node(body: str):
    imports = "\n".join([
        f"import * as model from {json.dumps((JS / 'thread-model.js').as_uri())};",
        f"import * as stream from {json.dumps((JS / 'stream.js').as_uri())};",
        f"import * as route from {json.dumps((JS / 'route.js').as_uri())};",
        f"import {{ setCurrentMode }} from {json.dumps((JS / 'gui-mode.js').as_uri())};",
        "setCurrentMode('advanced');",     # USO-T19: the names of advanced mode; simple mode has its own in test_uso_t19.py
    ])
    result = subprocess.run([NODE, *ENGLISH, "--input-type=module", "-e", imports + "\n" + body], capture_output=True, text=True,
                            encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def raw(name: str) -> str:
    return (JS / name).read_text(encoding="utf-8")


def event(cursor, kind="message", status=None, **data):
    return {"cursor": cursor, "kind": kind, "tool_status": status, "data": data}


def block(item) -> str:
    return f"id: {item['cursor']}\nevent: item\ndata: {json.dumps(item)}"


# --- the order and the cursor ------------------------------------------------------------------------------------------

@needs_node
def test_events_are_drawn_in_cursor_order_whatever_order_they_arrive_in():
    events = [event(3, "tool", "in_progress", title="Edit file", locations=[{"path": "C:\\area\\notes\\plan.md"}]),
              event(1, "message", text="Hello"), event(2, "thought", text="thinking"),
              event(4, "diff", path="C:\\area\\notes\\plan.md", oldText="a", newText="b"),
              event(5, "plan", entries=[{"content": "Write it", "status": "pending"}]),
              event(6, "usage", used=120, size=1000), event(7, "end_turn", stop_reason="end_turn"), event(8, "error", status="failed")]
    result = node(f"""
      const page = {{ events: {json.dumps(events)}, next_cursor: 8, active: false, consent_configured: true }};
      const state = model.mergeAcpPage(model.createAcpThread(), page);
      console.log(JSON.stringify({{ cursor: state.cursor, kinds: model.groupAcpEvents(state.events).map((item) => item.kind),
        active: state.active, loaded: state.loaded }}));
    """)
    assert result == {"cursor": 8, "kinds": ["message", "thought", "tool", "diff", "plan", "usage", "end_turn", "error"],
                      "active": False, "loaded": True}


@needs_node
def test_each_kind_reads_into_its_own_fields_and_usage_is_session_usage_not_quota():
    result = node(f"""
      const view = (e) => model.acpEventView(e);
      console.log(JSON.stringify({{
        tool: view({json.dumps(event(1, "tool", "failed", title="Run", locations=[{"path": "/w/a.txt"}]))}),
        diff: view({json.dumps(event(2, "diff", content=[{"type": "diff", "path": "/w/a.txt", "oldText": "x", "newText": "y"}]))}),
        plan: view({json.dumps(event(3, "plan", entries=[{"content": "One", "status": "pending"}, {"content": ""}]))}),
        usage: view({json.dumps(event(4, "usage", used=5, size=10, cost={"amount": 0.5, "currency": "USD"}))}),
        ends: {json.dumps([event(5, "end_turn", stop_reason=reason) for reason in ("cancelled", "end_turn", "mode_changed", "max_tokens")])}
          .map((item) => view(item).stop),
        error: view({json.dumps({"cursor": 6, "kind": "error", "tool_status": None, "data": {"status": "failed"}})}) }}));
    """)
    assert result["tool"]["status"] == "failed" and result["tool"]["paths"] == ["/w/a.txt"] and result["tool"]["title"] == "Run"
    assert result["diff"]["diffs"] == [{"path": "/w/a.txt", "oldText": "x", "newText": "y"}]
    assert [row["text"] for row in result["plan"]["rows"]] == ["One"]
    assert result["usage"]["used"] == 5 and result["usage"]["size"] == 10 and result["usage"]["cost"] == {"amount": 0.5, "currency": "USD"}
    # A turn that just ends gives no reason; the known ones say it in plain words, never with the code of the protocol.
    assert [text.split(",")[0] for text in result["ends"]] == [
        "the turn was cut before it finished. It happens", "", "The app switched to a mode with more permissions", "max_tokens"]
    assert result["error"]["text"] == "failed"
    cards = raw("thread-cards.js")
    assert "thread.acp.usage" in cards and "quota" not in cards[cards.index("export function AcpCard"):].lower()   # session usage, not a quota
    assert "stop_reason" not in cards and "view.stop" in cards                                                    # end_turn shows its reason


@needs_node
def test_a_stream_of_message_chunks_reads_as_one_block_and_keeps_the_place_of_the_rest():
    result = node(f"""
      const state = model.mergeAcpEvents(model.createAcpThread(), {json.dumps([event(1, text="Hel"), event(2, text="lo"),
                                                                                   event(3, "tool", "pending", title="T"), event(4, text="Bye")])});
      const groups = model.groupAcpEvents(state.events);
      console.log(JSON.stringify(groups.map((item) => [item.kind, item.view.text || item.view.title, item.cursor])));
    """)
    assert result == [["message", "Hello", 2], ["tool", "T", 3], ["message", "Bye", 4]]


# --- the stream and reconnecting ---------------------------------------------------------------------------------------

@needs_node
def test_reconnecting_from_the_last_cursor_neither_repeats_nor_loses_an_event():
    items = [event(index, text=f"m{index}") for index in range(1, 8)]
    result = node(f"""
      const items = {json.dumps(items)};
      const blocks = (list) => list.map((item) => stream.parseBlock("id: " + item.cursor + "\\nevent: item\\ndata: " + JSON.stringify(item)));
      let state = model.createAcpThread();
      // first connection: the page after=0, then items 3 and 4 over the stream (3 arrives twice)
      state = model.mergeAcpPage(state, {{ events: items.slice(0, 2), next_cursor: 2, active: true, consent_configured: true }});
      for (const block of blocks([items[2], items[2], items[3]])) state = model.applyAcpStreamBlock(state, block);
      const path = model.acpStreamPath("abc", state.cursor);
      // the stream drops; the page after the cursor brings 4 again and 5, 6; the second connection starts from 6
      state = model.mergeAcpPage(state, {{ events: items.slice(3, 6), next_cursor: 6, active: true }});
      for (const block of blocks([items[5], items[6]])) state = model.applyAcpStreamBlock(state, block);
      console.log(JSON.stringify({{ path, cursors: state.events.map((item) => item.cursor), cursor: state.cursor,
        again: model.acpStreamPath("abc", state.cursor) }}));
    """)
    assert result["path"] == "/gui/api/threads/acp/abc/stream?after=4"
    assert result["cursors"] == [1, 2, 3, 4, 5, 6, 7] and result["cursor"] == 7 and result["again"].endswith("after=7")


@needs_node
def test_a_late_or_malformed_block_changes_nothing():
    result = node(f"""
      let state = model.mergeAcpEvents(model.createAcpThread(), {json.dumps([event(1), event(2)])});
      const same = (block) => model.applyAcpStreamBlock(state, block) === state || JSON.stringify(model.applyAcpStreamBlock(state, block)) === JSON.stringify(state);
      console.log(JSON.stringify([same(null), same({{ type: "item", data: "not json" }}), same({{ type: "item", data: JSON.stringify({{ cursor: 0, kind: "message" }}) }}),
        same({{ type: "item", data: JSON.stringify({{ cursor: 9, kind: "unknown" }}) }}), same({{ type: "message", data: "x" }}),
        same(stream.parseBlock(": connected"))]));
    """)
    assert result == [True] * 6


def test_the_thread_follows_from_the_cursor_it_holds_and_reads_the_page_when_a_stream_ends():
    thread = raw("thread.js")
    assert 'acpPath(threadId, "?after=" + current.current.cursor)' in thread          # the page starts at the cursor (0 the first time)
    assert "acpStreamPath(threadId, current.current.cursor)" in thread and '"Last-Event-ID": String(current.current.cursor)' in thread
    assert "readPage()" in thread and "ACP_RECONNECT_MS" in thread
    follow = thread[thread.index("async function follow()"):thread.index("follow();")]
    assert follow.index("readPage()") < follow.index("fetch(acpStreamPath")           # the first thing is the page, then the stream


# --- cancelling and sending --------------------------------------------------------------------------------------------

@needs_node
def test_the_controls_follow_the_state_of_the_session():
    result = node("""
      const base = model.createAcpThread();
      console.log(JSON.stringify([model.acpComposerState(base), model.acpComposerState({ ...base, loaded: true }),
        model.acpComposerState({ ...base, loaded: true, active: true }), model.acpComposerState({ ...base, loaded: true, lost: true, active: true })]));
    """)
    assert result == ["loading", "idle", "active", "lost"]


def test_cancel_runs_while_active_and_send_runs_when_it_is_not():
    thread = raw("thread.js")
    assert 'act("/cancel", {}, () => {})' in thread and 'act("/prompts", { text: text.trim() }' in thread
    active = thread[thread.index('${state === "active" && html`'):thread.index('${state === "idle" && html`')]
    assert "thread.acp.cancel" in active and "<textarea" not in active
    idle = thread[thread.index('${state === "idle" && html`'):]
    assert "thread.acp.send" in idle and "thread.acp.cancel" not in idle
    assert 'apiPost(acpPath(threadId, path), token, body)' in thread
    # a 409 (a turn is already running) is shown as the text of the error, and the session is not given up for it
    assert "setError(failure)" in thread and "errorText(error)" in thread
    assert "isAcpLost(failure)" in thread[thread.index("async function act("):]


# --- untrusted text ----------------------------------------------------------------------------------------------------

@needs_node
def test_what_the_agent_sends_stays_text_and_paths_stay_whole():
    hostile = '<img src=x onerror=alert(1)> <a href="javascript:alert(2)">go</a> $(rm -rf /) `calc`'
    path = "C:\\Users\\someone\\area\\notes\\a very long folder name\\file.md"
    result = node(f"""
      const e = {json.dumps(event(1, "tool", "completed", title=hostile, locations=[{"path": path}], content=[{"type": "content", "content": {"type": "text", "text": hostile}}]))};
      const view = model.acpEventView(e);
      console.log(JSON.stringify({{ title: view.title, text: view.text, paths: view.paths }}));
    """)
    assert result["title"] == hostile and result["text"] == hostile and result["paths"] == [path]


def test_no_html_no_opening_links_and_no_commands_in_the_thread():
    for name in ("thread.js", "thread-cards.js", "thread-model.js"):
        text = raw(name)
        assert not re.search(r"innerHTML|dangerouslySetInnerHTML|__html|insertAdjacentHTML|document\.write|\beval\(|new Function", text), name
    cards = raw("thread-cards.js")
    acp = cards[cards.index("// ACP-T04: one block"):]
    assert "<a " not in acp and "href=" not in acp and "window.open" not in acp           # a path or a link of the agent never opens
    assert "<code>${path}</code>" in acp and "<code>${diff.path}</code>" in acp          # shown as text, whole
    model = raw("thread-model.js")
    assert not re.search(r"fetch\(|apiGet|apiPost|document\.|window\.", model[model.index("// ACP-T04"):])


# --- permissions: said once --------------------------------------------------------------------------------------------

@needs_node
def test_the_permissions_notice_exists_only_while_the_consent_is_not_configured():
    result = node("""
      const base = model.createAcpThread();
      const state = (page) => model.mergeAcpPage(base, page);
      console.log(JSON.stringify([model.acpNeedsConsentNotice(base),
        model.acpNeedsConsentNotice(state({ events: [], next_cursor: 0, active: false, consent_configured: false })),
        model.acpNeedsConsentNotice(state({ events: [], next_cursor: 0, active: false, consent_configured: true }))]));
    """)
    assert result == [False, True, False]


def test_the_permissions_notice_is_drawn_once_with_a_link_to_apps_and_never_asks_on_each_send():
    thread = raw("thread.js"); thread = thread[:thread.index("export function AcpStart")]   # the thread view; the start view has its own notice
    assert thread.count("thread.acp.consent_missing") == 1 and thread.count("acpNeedsConsentNotice(thread)") == 1
    notice = thread[thread.index("acpNeedsConsentNotice(thread) &&"):]
    assert 'href="#apps"' in notice[:400]
    send = thread[thread.index("const send ="):thread.index("const cancel =")]
    assert "consent" not in send.lower()                                          # no question, no check at each message


# --- a session that is gone --------------------------------------------------------------------------------------------

@needs_node
def test_an_error_block_or_a_404_ends_the_conversation_without_retrying():
    result = node("""
      const base = model.mergeAcpPage(model.createAcpThread(), { events: [], next_cursor: 0, active: true, consent_configured: true });
      const lost = model.applyAcpStreamBlock(base, stream.parseBlock('event: error\\ndata: {"code":"not_found","message":"ACP session not found"}'));
      console.log(JSON.stringify({ lost: lost.lost, active: lost.active, lost404: model.isAcpLost({ status: 404 }), other: model.isAcpLost({ status: 409 }),
        none: model.isAcpLost(null), composer: model.acpComposerState(lost) }));
    """)
    assert result == {"lost": True, "active": False, "lost404": True, "other": False, "none": False, "composer": "lost"}


def test_a_lost_session_stops_the_loop_and_says_it_was_deleted_expired_or_never_saved():
    thread = raw("thread.js")
    follow = thread[thread.index("async function follow()"):thread.index("follow();")]
    assert 'if (response.status === 404) { commit({ ...current.current, lost: true, active: false }); return; }' in follow
    assert "if (current.current.lost) return;" in follow and "while (!stopped && !current.current.lost && current.current.active)" in follow
    assert 'state === "lost" && html`<p class="message error" role="alert">${t("thread.acp.lost")}' in thread
    en = (STATIC_DIR / "i18n" / "en" / "thread.js").read_text(encoding="utf-8")
    # ACP-T05: the history is saved to disk, so the old phrase («lives in memory») is false; this is what the notice says now
    es = (STATIC_DIR / "i18n" / "es" / "thread.js").read_text(encoding="utf-8")
    assert '"thread.acp.lost": "This conversation was deleted, expired, or was never saved."' in en and "lives in memory" not in en
    assert '"thread.acp.lost": "Esta conversación se borró, caducó o nunca se guardó."' in es and "vive en memoria" not in es


# --- the route and the screen that draws it ----------------------------------------------------------------------------

@needs_node
def test_the_acp_route_is_a_thread_of_new_and_leaves_the_others_alone():
    result = node("""
      console.log(JSON.stringify([route.parseRoute("#new/acp/abc%20d"), route.acpThreadHref("abc d"), route.parseRoute("#new/run/r1"),
        route.parseRoute("#new/team/t1").kind, route.parseRoute("#new/plan/p1").kind, route.parseRoute("#new")]));
    """)
    assert result[0] == {"section": "new", "id": "abc d", "kind": "acp", "agent": None} and result[1] == "#new/acp/abc%20d"
    assert result[2] == {"section": "new", "id": "r1"} and result[3:5] == ["team", "plan"] and result[5] == {"section": "new", "id": None}
    session = raw("new-session.js")
    assert 'if (runId && route.kind === "acp") return html`<${AcpThread} key=${runId} token=${token} threadId=${runId} agent=${route.agent || ""} />`;' in session
    assert session.index('route.kind === "acp"') < session.index("if (runId) return html`<${RunThread}")


def test_the_header_is_the_thread_header_with_refresh_and_the_shortcuts_with_their_own_scope():
    thread = raw("thread.js")
    acp = thread[thread.index("export function AcpThread"):]
    assert 'thread.refresh' in acp and "setEpoch((value) => value + 1)" in acp
    assert '<${Shortcuts} mode=${currentMode()} sessionId="" project=${null} scope="acp"' in acp
    assert 'onRefresh=${() => setEpoch((value) => value + 1)} busy=${busy}' in acp


# --- texts, help, CSS --------------------------------------------------------------------------------------------------

def test_thread_texts_exist_in_english_and_spanish_and_help_in_both():
    en = (STATIC_DIR / "i18n" / "en" / "thread.js").read_text(encoding="utf-8")
    es = (STATIC_DIR / "i18n" / "es" / "thread.js").read_text(encoding="utf-8")
    keys = lambda text: set(re.findall(r'^  "(thread\.acp\.[\w.]+)":', text, re.M))
    assert keys(en) == keys(es) and len(keys(en)) >= 25
    assert '"thread.acp.cancel": "Cancel turn"' in en and '"thread.acp.cancel": "Cancelar turno"' in es
    runs_es = (STATIC_DIR / "i18n" / "es" / "runs.js").read_text(encoding="utf-8")
    help_en = raw("help-text-runs.js")
    thread = raw("thread.js")
    for topic in ("acp_thread.section", "acp_thread.cancel", "acp_thread.text", "acp_thread.send"):
        assert f'"{topic}": {{' in help_en and f'"help.{topic}": {{' in runs_es, topic
        assert f'topic="{topic}"' in thread
    for topic in ("acp_thread.cancel", "acp_thread.text", "acp_thread.send"):
        assert f'helpFor("{topic}")' in thread, topic


def test_the_css_block_uses_variables_targets_and_forced_colors_without_inline_style():
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    block = css[css.index("/* ACP-T04:"):]
    assert "var(--target)" in block and "@media (forced-colors: active)" in block and "overflow-wrap: anywhere" in block
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgb\(|hsl\(", block)
    for name in ("thread.js", "thread-cards.js"):
        assert "style=" not in raw(name)


# --- ACP-T04 round 3b: the first message is written in the thread view (#new/acp-new/<package>) -------------------------

@needs_node
def test_the_start_route_carries_the_encoded_package_and_does_not_collide_with_a_session_id():
    result = node("""
      console.log(JSON.stringify([route.acpStartHref("office__area one"), route.parseRoute("#new/acp-new/office__area%20one"),
        route.parseRoute("#new/acp/acp-new"), route.parseRoute("#new/acp-new/a%2Fb"), route.parseRoute("#new/acp/abc")]));
    """)
    assert result[0] == "#new/acp-new/office__area%20one"
    assert result[1] == {"section": "new", "id": "office__area one", "kind": "acp-new", "agent": None}
    assert result[2] == {"section": "new", "id": "acp-new", "kind": "acp", "agent": None}             # a session literally named acp-new stays a session
    assert result[3]["id"] == "a/b" and result[4]["kind"] == "acp"


def test_new_session_draws_the_start_before_the_thread_and_both_before_the_run():
    session = raw("new-session.js")
    start = 'if (runId && route.kind === "acp-new") return html`<${AcpStart} key=${runId + ":" + (route.agent || "")} token=${token} bundle=${runId} agent=${route.agent || ""} />`;'
    assert start in session and 'route.kind === "acp") return html`<${AcpThread}' in session
    assert session.index(start) < session.index('route.kind === "acp")') < session.index("if (runId) return html`<${RunThread}")


@needs_node
def test_the_first_message_body_and_the_started_id():
    result = node("""
      console.log(JSON.stringify([model.acpStartBody("o__a", "  Please summarize  "), model.acpStartBody("o__a", "  "),
        model.acpStartBody("", "hi"), model.acpStartBody("o__a", null), model.acpStartedId({ id: "abc" }), model.acpStartedId({}),
        model.acpStartedId(null), model.acpConsentReadPath("o__a b"), model.ACP_START_PATH]));
    """)
    assert result == [{"bundle": "o__a", "text": "Please summarize"}, None, None, None, "abc", "", "",
                      "/gui/api/connections/codex_acp/consent?bundle=o__a%20b", "/gui/api/threads/acp"]


@needs_node
@pytest.mark.parametrize("reason", ["acp_unavailable", "acp_activation_required", "acp_probe_required", "acp_area_required",
                                    "acp_session_limit", "executor_paused_changed", "executor_stopped_by_person"])
def test_a_409_of_the_start_reads_acp_unavailable_with_its_reason_and_keeps_cli_as_an_option(reason):
    result = node(f"""console.log(JSON.stringify(model.acpStartFailure({{ status: 409, details: {{ reason: {json.dumps(reason)} }} }})));""")
    assert result == {"unavailable": True, "reason": reason, "titleKey": "thread.acp.unavailable", "textKey": "thread.acp.reason." + reason, "message": ""}
    for lang in ("en", "es"):
        text = (STATIC_DIR / "i18n" / lang / "thread.js").read_text(encoding="utf-8")
        assert f'"thread.acp.reason.{reason}":' in text and '"thread.acp.unavailable":' in text and '"thread.acp.choose_cli":' in text


@needs_node
def test_other_start_failures_are_plain_text():
    result = node("""console.log(JSON.stringify([model.acpStartFailure({ status: 500, message: "boom" }), model.acpStartFailure(null),
      model.acpStartFailure({ status: 404 }), model.acpStartFailure({ status: 409, details: { reason: "other" } })]));""")
    assert result[0]["unavailable"] is False and result[0]["message"] == "boom" and result[0]["titleKey"] == ""
    assert result[1]["textKey"] == "thread.acp.start.failed" and result[2]["reason"] == "not_found" and result[3]["unavailable"] is False


def test_the_start_component_posts_once_replaces_the_entry_and_never_switches_transport():
    thread = raw("thread.js")
    start = thread[thread.index("export function AcpStart"):]
    assert start.count("apiPost(") == 1 and "apiPost(ACP_START_PATH, token, body)" in start
    assert "/gui/api/runs" not in start and "threads/runs" not in start and "/setup/console" not in start
    assert start.count("location.replace(acpThreadHref(id, agent))") == 1 and "location.hash" not in start      # no extra history entry
    assert start.index("location.replace(acpThreadHref(id, agent))") < start.index("setFailure(acpStartFailure(error")
    assert 'href="#new"' in start and "thread.acp.choose_cli" in start and "failure.unavailable" in start
    assert "<textarea" in start and "acp_thread.start_text" in start and "acp_thread.start" in start
    # the permissions notice is read once for the package, not on every keystroke or message
    assert start.count("apiGet(acpConsentReadPath(bundle), token)") == 1 and "}, [bundle, token]);" in start
    assert "consent.configured !== true" in start and "thread.acp.consent_missing" in start


def test_the_start_text_is_plain_text():
    start = raw("thread.js")
    start = start[start.index("export function AcpStart"):]
    assert "innerHTML" not in start and "dangerouslySetInnerHTML" not in start and "<code>${bundle}</code>" in start


def test_the_start_texts_and_help_exist_in_both_languages():
    en = (STATIC_DIR / "i18n" / "en" / "thread.js").read_text(encoding="utf-8")
    es = (STATIC_DIR / "i18n" / "es" / "thread.js").read_text(encoding="utf-8")
    for key in ("title", "area", "label", "button", "starting", "failed", "not_found"):
        assert f'"thread.acp.start.{key}":' in en and f'"thread.acp.start.{key}":' in es, key
    runs_en = raw("help-text-runs.js")
    runs_es = (STATIC_DIR / "i18n" / "es" / "runs.js").read_text(encoding="utf-8")
    for topic in ("acp_thread.start_text", "acp_thread.start", "acp_thread.cli"):
        assert f'"{topic}": {{' in runs_en and f'"help.{topic}": {{' in runs_es, topic
        assert f'helpFor("{topic}")' in raw("thread.js") and f'topic="{topic}"' in raw("thread.js")


@needs_node
def test_mode_warning_rejection_and_changed_turn_have_words_in_the_conversation():
    result = node("""
      const state = model.mergeAcpPage(model.createAcpThread(), { events: [], next_cursor: 0,
        active: true, mode_warning: true });
      const failure = model.acpStartFailure({ status: 409, details: { reason: "acp_mode_rejected_read" } });
      const ended = model.acpEventView({ kind: "end_turn", cursor: 1, data: { stop_reason: "mode_changed" } });
      const saved = model.mergeAcpPage(model.createAcpThread(), { saved: true, events: [
        { kind: "end_turn", cursor: 1, data: { stop_reason: "mode_changed" } }], next_cursor: 1, active: false });
      console.log(JSON.stringify({ warning: state.modeWarning, reason: failure.reason, textKey: failure.textKey,
        stop: ended.stop, savedStop: model.acpEventView(saved.events[0]).stop }));
    """)
    assert result["warning"] is True
    assert result["reason"] == "acp_mode_rejected_read"
    assert result["textKey"] == "thread.acp.reason.acp_mode_rejected_read"
    assert result["stop"] == result["savedStop"]
    assert result["stop"] == "The app switched to a mode with more permissions, so this turn was stopped. Start another conversation to go on."
    assert 'thread.modeWarning && state !== "lost"' in raw("thread.js")
    assert 'location.replace(acpThreadHref(id, agent))' in raw("thread.js")
    assert 'onClick=${start}' in raw("thread.js")
    for lang in ("en", "es"):
        text = (STATIC_DIR / "i18n" / lang / "thread.js").read_text(encoding="utf-8")
        for key in ("thread.acp.mode_warning", "thread.acp.mode_changed", "thread.acp.reason.acp_mode_rejected_read",
                    "thread.acp.reason.acp_mode_rejected_write"):
            assert f'"{key}":' in text


@needs_node
def test_both_mode_refusals_have_explanations():
    result = node("""
      console.log(JSON.stringify(['acp_mode_rejected_read', 'acp_mode_rejected_write'].map((reason) =>
        model.acpStartFailure({ status: 409, details: { reason } }).textKey)));
    """)
    assert result == ["thread.acp.reason.acp_mode_rejected_read", "thread.acp.reason.acp_mode_rejected_write"]


# --- SEC-T22: a message that looks like it holds a secret waits for a person ---------------------------------------------

HELD_TEXT = "Use the key sk-FAKEsynthetic0123456789ABCDEFGH to call the service."
HELD_SAMPLE = "secret_key: sk-…FGH"
APP_OF = {"": "Codex", "my-agent": "Studio helper", "gone": {"en": "the app", "es": "la app"}}

HELD_PAGE = r"""
  const DATA = JSON.parse(process.env.DATA);
  const { render, html } = await import(__PREACT__);
  const { AcpThread, AcpStart } = await import(__THREAD__);
  const { ApprovalsView } = await import(__APPROVALS__);
  const { setCurrentMode } = await import(__MODE__);
  const { setLanguage, t } = await import(__I18N__);
  setCurrentMode(DATA.mode); setLanguage(DATA.lang);
  document.hidden = false;
  document.addEventListener = () => {}; document.removeEventListener = () => {};
  globalThis.sessionStorage = storage;
  const saved = [];                                        // anything written on the disk of the browser would be here
  storage.setItem = (key, value) => saved.push([key, value]);
  globalThis.getComputedStyle = () => ({ overflowY: "visible" });
  const replaced = [];
  location.replace = (href) => replaced.push(href);
  const root = document.createElement("div");
  const posts = [];
  const answers = [];                                      // the next answers to a send, in order
  let items = [];                                          // what «Approvals» lists
  const reply = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
  const refuse = (details, status = 409) => reply({ detail: { code: "invalid_state", message: "private server detail", details } }, status);
  const review = (id) => refuse({ reason: "secret_review_required", approval_id: id, secret_types: ["secret_key"], masked_sample: DATA.sample });
  globalThis.fetch = async (path, options = {}) => {
    const url = String(path);
    if (options.method === "POST") {
      posts.push([url, JSON.parse(options.body || "{}")]);
      if (!answers.length) throw new Error("Unexpected POST: " + url);
      return answers.shift();
    }
    if (url.startsWith("/gui/api/threads/acp/c1?after=")) return reply({ events: [], next_cursor: 0, active: false, consent_configured: true });
    if (url === "/gui/api/acp-agents") return reply({ agents: [{ id: "my-agent", name: "Studio helper" }] });
    if (url.startsWith("/gui/api/connections/codex_acp/consent")) return reply({ configured: true });
    if (url === "/gui/api/approvals") return reply({ items });
    if (url === "/gui/api/approvals/recent") return reply({ items: [], days: 7, limit: 20 });
    if (url.startsWith("/gui/api/executors/launches")) return reply({ launches: [] });
    throw new Error("Unexpected fetch: " + url);
  };
  const said = (node = root) => node.textContent.replace(/\s+/g, " ").trim();
  const byClass = (name) => allElements(root).filter((node) => hasClass(node, name));
  const settle = (ms = 40) => new Promise((resolve) => setTimeout(resolve, ms));
  const box = () => allElements(root).find((node) => node.localName === "textarea");
  const button = (text) => allElements(root).find((node) => node.localName === "button" && said(node) === text);
  const press = async (text) => { const node = button(text); if (!node || node.disabled) throw new Error("no button: " + text + " | " + said()); node.emit("click", { target: node, currentTarget: node }); await settle(); };
  const write = async (text) => { box().value = text; box().emit("input", { target: box(), currentTarget: box() }); await settle(); };
  const note = () => { const found = byClass("acp-held")[0]; return found ? { text: said(found), role: found.getAttribute("role"),
    links: allElements(found).filter((node) => node.localName === "a").map((node) => [said(node), node.getAttribute("href")]) } : null; };
  const SEND = t(DATA.first ? "thread.acp.start.button" : "thread.acp.send");
  const show = async () => {
    render(DATA.first ? html`<${AcpStart} key="s" token="t" bundle="cafe__menu" agent=${DATA.agent} />`
      : html`<${AcpThread} key="c1" token="t" threadId="c1" agent=${DATA.agent} />`, root);
    await waitUntil(() => box() && !box().disabled, 4000, "the box: " + said());
    await settle();
  };
  const leave = async () => { render(null, root); await settle(); };
  const decide = (id, decision) => window.dispatchEvent({ type: "multiagent:approval-decided", detail: { id, decision } });
  const done = (value) => process.stdout.write(JSON.stringify({ ...value, posts, saved, replaced, send: SEND }) + "\n", () => process.exit(0));
"""


def held_page(body: str, *, first=False, mode="simple", lang="en", agent=""):
    from tests.test_gui9_launch import DOM_PRELUDE
    script = DOM_PRELUDE + HELD_PAGE + body
    for token, target in {"__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js", "__THREAD__": JS / "thread.js",
                          "__APPROVALS__": STATIC_DIR / "extensions" / "approvals" / "index.js",
                          "__MODE__": JS / "gui-mode.js", "__I18N__": JS / "i18n.js"}.items():
        script = script.replace(token, json.dumps(target.as_uri()))
    data = {"first": first, "mode": mode, "lang": lang, "agent": agent, "text": HELD_TEXT, "sample": HELD_SAMPLE}
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8",
                          timeout=60, cwd=STATIC_DIR, env={**os.environ, "DATA": json.dumps(data)})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def app_of(agent, lang):
    return APP_OF[agent] if isinstance(APP_OF[agent], str) else APP_OF[agent][lang]


TECHNICAL = re.compile(r"\b(CLI|ACP|MCP|API|JSON|prompt|hilo|thread|draft|workflow|executor|agente?|secret_key)\b", re.I)


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("first, agent", [(False, ""), (False, "my-agent"), (True, ""), (True, "gone")])
def test_a_held_message_keeps_its_text_leads_to_the_approval_and_is_sent_once_after_it(first, agent, lang):
    out = held_page(r"""
      await show(); await write(DATA.text);
      answers.push(review("ap-1")); await press(SEND);
      const waiting = { note: note(), box: box().value, page: said() };
      await leave(); decide("ap-1", "approved"); await show();        // «Approvals» and back
      const approved = { note: note(), box: box().value, sent: posts.length };
      answers.push(DATA.first ? reply({ id: "c2" }) : reply({ ok: true })); await press(SEND);
      const after = { note: note(), box: box()?.value ?? "" };
      if (DATA.first) await leave(), await show();
      done({ waiting, approved, after, again: { note: note(), box: box().value } });
    """, first=first, agent=agent, lang=lang)
    app, waiting, approved = app_of(agent, lang), out["waiting"], out["approved"]
    path = "/gui/api/threads/acp" if first else "/gui/api/threads/acp/c1/prompts"
    plain = {"text": HELD_TEXT, **({"bundle": "cafe__menu"} if first else {}), **({"agent": agent} if first and agent else {})}
    assert out["posts"] == [[path, plain], [path, {**plain, "approval_id": "ap-1"}]]     # the person pressed twice; nothing sent itself
    assert waiting["box"] == approved["box"] == HELD_TEXT and approved["sent"] == 1
    assert waiting["note"]["role"] == "alert" and "private server detail" not in waiting["page"]
    assert waiting["note"]["links"] == [["Go to “Approvals”" if lang == "en" else "Ir a «Aprobaciones»", "#approvals/ap-1"]]
    assert app in waiting["note"]["text"] and out["send"] in waiting["note"]["text"]
    assert ("It was not sent" if lang == "en" else "No se envió") in waiting["note"]["text"]
    assert ("You approved this message" if lang == "en" else "Aprobaste este mensaje") in approved["note"]["text"]
    assert app in approved["note"]["text"] and out["send"] in approved["note"]["text"]
    assert "sk-…FGH" in waiting["note"]["text"] and "FAKEsynthetic" not in waiting["note"]["text"]
    for shown in (waiting["note"]["text"], approved["note"]["text"]):
        assert not TECHNICAL.search(shown), shown                                        # simple mode: plain words
    assert out["after"]["note"] is None and (first or out["after"]["box"] == "")          # a first message leaves for its conversation
    assert out["again"] == {"note": None, "box": ""}
    assert out["replaced"] == (["#new/acp/c2" + (f"/agent/{agent}" if agent else "")] if first else [])
    assert HELD_TEXT not in json.dumps(out["saved"]) and "ap-1" not in json.dumps(out["saved"])


@needs_node
@pytest.mark.parametrize("first", [False, True])
def test_another_text_asks_again_and_a_rejected_or_failed_send_can_go_on(first):
    out = held_page(r"""
      await show(); await write(DATA.text);
      answers.push(review("ap-1")); await press(SEND);
      await write(DATA.text + " Now."); const edited = note();
      answers.push(review("ap-2")); await press(SEND);                 // another text: without the first approval
      const second = note();
      decide("ap-1", "approved"); await settle(); const other = note();   // the approval of another text says nothing here
      decide("ap-2", "rejected"); await settle(); const rejected = note();
      answers.push(review("ap-3")); await press(SEND);
      decide("ap-3", "approved"); await settle();
      answers.push(refuse({ reason: DATA.first ? "acp_session_limit" : "busy" })); await press(SEND);
      const failed = { note: note(), box: box().value };
      answers.push(DATA.first ? reply({ id: "c2" }) : reply({ ok: true })); await press(SEND);
      done({ edited, second, other, rejected, failed });
    """, first=first)
    bodies = [body for _path, body in out["posts"]]
    assert [body.get("approval_id") for body in bodies] == [None, None, None, "ap-3", "ap-3"]
    assert out["edited"] is None and out["second"]["links"][0][1] == "#approvals/ap-2"
    assert out["other"] == out["second"]
    assert "rejected" in out["rejected"]["text"] and out["rejected"]["links"] == []
    assert out["failed"]["box"] == HELD_TEXT + " Now." and "You approved this message" in out["failed"]["note"]["text"]


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("first", [False, True])
def test_a_message_the_settings_do_not_let_out_offers_no_approval_and_says_so(first, lang):
    out = held_page(r"""
      await show(); await write(DATA.text);
      answers.push(refuse({ reason: "egress_blocked", secret_types: ["secret_key"], masked_sample: DATA.sample })); await press(SEND);
      const blocked = { note: note(), box: box().value };
      await write("Hello"); const clean = note();
      answers.push(DATA.first ? reply({ id: "c2" }) : reply({ ok: true })); await press(SEND);
      done({ blocked, clean });
    """, first=first, lang=lang)
    text = out["blocked"]["note"]["text"]
    assert out["blocked"]["box"] == HELD_TEXT and out["blocked"]["note"]["links"] == [] and out["clean"] is None
    assert ("settings of this computer" if lang == "en" else "ajustes de este equipo") in text and "sk-…FGH" in text
    assert not TECHNICAL.search(text) and ("pprov" if lang == "en" else "proba") not in text      # nothing to approve is offered
    assert "approval_id" not in out["posts"][1][1]


@needs_node
def test_a_text_without_secrets_is_sent_as_before_and_deleting_the_conversation_forgets_the_wait():
    out = held_page(r"""
      await show(); await write("Hello");
      answers.push(reply({ ok: true })); await press(SEND);
      const plain = { note: note(), box: box().value };
      await write(DATA.text); answers.push(review("ap-1")); await press(SEND);
      await press(t("thread.acp.delete"));
      answers.push(reply({ ok: true }));
      await press(t("thread.acp.delete.yes"));
      const deleted = { note: note(), page: said() };
      await leave(); await show();
      done({ plain, deleted, again: note() });
    """, mode="advanced")
    assert out["posts"][0] == ["/gui/api/threads/acp/c1/prompts", {"text": "Hello"}] and out["plain"] == {"note": None, "box": ""}
    assert out["deleted"]["note"] is None and "The conversation was deleted." in out["deleted"]["page"] and out["again"] is None


LIVE_ITEM = {"id": "ap-1", "kind": "secret_send", "state": "pending", "secret_types": ["secret_key"], "masked_sample": HELD_SAMPLE,
             "created_at": "2026-12-31T18:00:00+00:00", "sha256": "a" * 64, "looks_like_project_file": False}


def live_item(agent="", conversation="", name="", **extra):
    place = {"conversation": conversation} if conversation else {"bundle": "cafe__menu"}
    return {**LIVE_ITEM, "destination": {"executor": agent or "codex_acp", "scope": "cafe/menu"},
            "location": {"source": "acp", **({"agent": agent} if agent else {}), **place}, **({"agent_name": name} if name else {}), **extra}


def approvals(body, data, lang="en"):
    script = (f"Object.defineProperty(globalThis, 'navigator', {{value: {{language: {json.dumps(lang)}}}, configurable: true}});\n"
              f"const m = await import({json.dumps((STATIC_DIR / 'extensions' / 'approvals' / 'model.js').as_uri())});\n"
              "const DATA = JSON.parse(process.env.DATA);\n")
    done = subprocess.run([NODE, "--input-type=module", "-e", script + body], capture_output=True, text=True, encoding="utf-8",
                          timeout=60, cwd=STATIC_DIR, env={**os.environ, "DATA": json.dumps(data)})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_approval_card_says_who_receives_a_live_message_and_leads_back_to_it(lang):
    items = [live_item(conversation="c1"), live_item(), live_item("my-agent", "c1", "Studio helper"), live_item("my-agent", name="Studio helper"),
             live_item("my-agent", "c1")]
    out = approvals("""
      const card = (item, mode) => { const view = m.describeApproval(item, mode, { launches: null });
        return { chat: view.chat, what: view.plain.what, risk: view.plain.risk, to: view.destination, from: view.location, reason: view.reason }; };
      console.log(JSON.stringify({ simple: DATA.map((item) => card(item, "simple")), advanced: DATA.map((item) => card(item, "advanced")),
        recent: DATA.map((item) => m.describeRecent({ ...item, state: "approved", consumed: true }, "simple")) }));
    """, items, lang)
    other = "Another app" if lang == "en" else "Otra app"
    names = ["Codex", "Codex", "Studio helper", "Studio helper", other]                    # an agent that was removed has no name
    hrefs = ["#new/acp/c1", "#new/acp-new/cafe__menu", "#new/acp/c1/agent/my-agent", "#new/acp-new/cafe__menu/agent/my-agent",
             "#new/acp/c1/agent/my-agent"]
    for card, name, href in zip(out["simple"], names, hrefs):
        assert card["what"].startswith(name) and name in card["risk"] and card["to"] == name
        assert ("live conversation" if lang == "en" else "conversación en vivo") in card["what"]
        assert card["chat"]["href"] == href and card["from"] == card["chat"]["title"]
        assert not TECHNICAL.search(json.dumps(card["what"] + card["risk"] + card["to"] + card["from"])) and "cafe__menu" not in card["from"]
    for row, name, href in zip(out["recent"], names, hrefs):
        assert name in row["what"] and row["chat"]["href"] == href and "my-agent" not in row["what"]
    codex, start, own, _own_start, gone = out["advanced"]                                    # advanced mode adds the ids
    assert codex["to"] == "codex_acp" and "c1" in codex["from"] and "cafe__menu" in start["from"]
    assert own["to"] == "Studio helper · my-agent" and gone["to"] == "my-agent"


@needs_node
def test_a_live_card_treats_the_name_of_an_agent_as_data():
    item = live_item("my-agent", "c1", "<b>" + "x" * 200)
    out = approvals("""
      const view = m.describeApproval(DATA, "simple", {});
      console.log(JSON.stringify({ to: view.destination, what: view.plain.what }));
    """, item)
    assert out["to"].startswith("<b>xxx") and len(out["to"]) <= 60 and out["what"].startswith(out["to"])
    source = (STATIC_DIR / "extensions" / "approvals" / "model.js").read_text(encoding="utf-8")
    assert "innerHTML" not in source + raw("thread.js")


def test_the_words_of_a_held_message_and_their_help_exist_in_both_languages():
    en, es = ((STATIC_DIR / "i18n" / lang / "thread.js").read_text(encoding="utf-8") for lang in ("en", "es"))
    keys = [set(re.findall(r'"(thread\.acp\.secret\.[\w.]+)":', text)) for text in (en, es)]
    assert keys[0] == keys[1] and len(keys[0]) >= 4
    help_en, help_es = raw("help-text-runs.js"), (STATIC_DIR / "i18n" / "es" / "runs.js").read_text(encoding="utf-8")
    assert '"acp_thread.approvals": {' in help_en and '"help.acp_thread.approvals": {' in help_es
    assert 'helpFor("acp_thread.approvals")' in raw("thread.js") and 'topic="acp_thread.approvals"' in raw("thread.js")
    model = raw("thread-model.js")
    assert "sessionStorage" not in raw("thread.js") + model and "localStorage" not in raw("thread.js") + model


HELD_BOX = r"""(() => {
  const box = (node) => node.getBoundingClientRect();
  const held = document.querySelector(".acp-held") || document.querySelector(".approvals-plain");
  const links = [...document.querySelectorAll(".acp-held a, .approvals-chat-link")];
  const area = document.querySelector("textarea");
  const seen = (node) => { const b = box(node); return b.width > 0 && b.height > 0 && b.left >= 0 && b.right <= innerWidth; };
  return { scroll: document.documentElement.scrollWidth - innerWidth, held: seen(held), text: held.textContent.length,
    clipped: [...held.querySelectorAll("p, a")].filter((node) => node.scrollWidth > node.clientWidth + 1 && getComputedStyle(node).display !== "inline").length,
    links: links.map((node) => [seen(node), Math.round(box(node).height), node.getAttribute("href")]),
    area: area ? seen(area) : null, value: area ? area.value : null };
})()"""


@needs_node
@needs_edge
def test_the_held_message_fits_a_phone_in_both_languages(tmp_path):
    """C6 at 390 px: the words, the text of the person and the way to the approval and back, without a sideways scroll."""
    from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
    from tests.test_gui5_t36 import SERIALIZE
    pages = {}
    for lang in ("en", "es"):
        for name, first, agent in (("thread", False, ""), ("start", True, "my-agent")):
            pages[f"{name}-{lang}"] = held_page(SERIALIZE + r"""
              await show(); await write(DATA.text);
              answers.push(review("ap-1")); await press(SEND);
              done({ html: root.childNodes.map(toHtml).join("") });
            """, first=first, agent=agent, lang=lang)["html"]
        pages[f"approval-{lang}"] = held_page(SERIALIZE + "items = [" + json.dumps(live_item("my-agent", "c1", "Studio helper")) + r"""];
          render(html`<${ApprovalsView} token="t" route=${{ section: "approvals", id: "ap-1" }} />`, root);
          await waitUntil(() => byClass("approvals-chat-link").length > 0, 5000, "the card: " + said());
          done({ html: root.childNodes.map(toHtml).join("") });
        """, lang=lang)["html"]
    file = tmp_path / "pages.json"
    file.write_text(json.dumps(pages), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(file))}, "utf8"));
      for (const [width, height] of [[390, 844], [1280, 800]]) for (const page of Object.keys(pages)) {{
        await resize(width, height);
        await load(`<main class="content">${{pages[page]}}</main>`, ".acp-held, .approvals-plain");
        cases.push({{ page, width, ...(await evaluate({json.dumps(HELD_BOX)})) }});
      }}
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
                             str(STATIC_DIR / "extensions" / "approvals" / "style.css"), str(EDGE), str(tmp_path / "edge-profile")],
                            capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    cases = json.loads(result.stdout)
    assert len(cases) == 12
    for case in cases:
        assert case["scroll"] <= 0 and case["held"] and case["text"] > 40 and case["clipped"] == 0, case
        assert case["links"] and all(seen and height >= 44 for seen, height, _href in case["links"]), case
        if case["page"].startswith("approval"):
            assert case["links"][0][2] == "#new/acp/c1/agent/my-agent", case
        else:
            assert case["area"] and case["value"] == HELD_TEXT and case["links"][0][2] == "#approvals/ap-1", case
