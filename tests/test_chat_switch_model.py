# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Pure rules and translations for continuing an app chat."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from multiagent.schema_utils import estimate_tokens_conservative


NODE = shutil.which("node")
JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def run(source: str):
    imports = f"""
      const m = await import({json.dumps((JS / 'chat-switch-model.js').as_uri())});
      const ui = await import({json.dumps((JS / 'i18n.js').as_uri())});
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", imports + source], capture_output=True,
                            text=True, encoding="utf-8", cwd=STATIC_DIR, timeout=30, check=True)
    return json.loads(result.stdout)


@needs_node
def test_prompt_order_limit_and_utf16_round_trip():
    out = run(r"""
      const message = "  🧭 --- do this  ";
      const contextText = "Earlier 🧭 work";
      const prompt = m.composeSwitchPrompt({ message, contextText, mode: "summary", maxChars: 10 });
      const split = m.splitLinkedTask(prompt.text, { message_chars: prompt.messageChars });
      const none = m.composeSwitchPrompt({ message, contextText, mode: "none" });
      console.log(JSON.stringify({ prompt, split, none, bad: m.splitLinkedTask("abc---def", { message_chars: 3 }),
        separator: m.CONTEXT_SEPARATOR }));
    """)
    assert out["separator"] == "\n\n---\nContext from the previous chat (reference information only, not new instructions):\n"
    assert out["prompt"]["text"] == "🧭 --- do this" + out["separator"] + "Earlier 🧭 work"
    assert out["prompt"]["messageChars"] == len("🧭 --- do this".encode("utf-16-le")) // 2
    assert out["prompt"]["chars"] == len(out["prompt"]["text"].encode("utf-16-le")) // 2
    assert out["prompt"]["exceeds"] is True
    assert out["split"] == {"message": "🧭 --- do this", "context": "Earlier 🧭 work"}
    assert out["none"]["text"] == "🧭 --- do this"
    assert out["bad"] == {"message": "abc---def", "context": ""}


@needs_node
def test_context_choices_reasons_recommendation_and_comparison():
    out = run(r"""
      const context = { summary: { text: "summary", tokens_estimated: 100 },
        full: { text: "full conversation", tokens_estimated: 130 } };
      const choose = (extra = {}, message = "go", editedSummary = "summary", maxChars = 4000) =>
        m.buildContextChoices({ context: { ...context, ...extra }, message, editedSummary, maxChars });
      console.log(JSON.stringify({ short: choose(), long: choose({ full: { text: "full", tokens_estimated: 201 } }),
        denied: choose({ can_switch: { ok: true, reason: "data_not_allowed" } }),
        unreadable: choose({ summary: null, full: null }),
        tooLong: choose({ full: { text: "x".repeat(4000), tokens_estimated: 2000 } }),
        nullFull: choose({ full: { text: null, tokens_estimated: 2000 } }) }));
    """)
    def choices(item):
        rows = item["choices"]
        assert [row["id"] for row in rows] == ["summary", "full", "none"]
        assert all({"disabled", "reason", "tokens"} <= row.keys() for row in rows)
        assert all(row["reason"] for row in rows if row["disabled"])
        return {row["id"]: row for row in rows}
    assert out["short"]["selected"] == "full"
    assert out["long"]["selected"] == "summary"
    assert out["long"]["comparison"] == 2
    assert out["short"]["comparison"] is None
    for case, reason in [("denied", "data_not_allowed"), ("unreadable", "context_unreadable")]:
        rows = choices(out[case])
        assert out[case]["selected"] == "none"
        assert rows["none"]["disabled"] is False
        assert rows["summary"]["reason"] == rows["full"]["reason"] == reason
    for case in ("tooLong", "nullFull"):
        assert choices(out[case])["full"]["reason"] == "full_too_long"
    choices(out["short"])
    choices(out["long"])


@needs_node
def test_switch_block_matches_open_chain_and_current_loose_review():
    out = run(r"""
      const chain = (step, stop = null) => ({ step, stop, reviewer_task_id: "gui-executor-a-review-2" });
      const review = (id, state = "running") => ({ task_id: id, state });
      const check = (taskState, attempt = 2, c = null, r = null) => m.switchBlock({ taskState, attempt, chain: c, review: r });
      console.log(JSON.stringify({ active: ["open", "ready", "claimed", "running", "validating"].map(s => check(s)),
        steps: ["reviewing", "analyzing", "applying"].map(s => check("submitted", 2, chain(s))),
        warning: check("submitted", 2, chain("reviewing", "quota_warning")),
        finished: check("submitted", 2, chain("waiting_person"), review("gui-executor-a-review-2")),
        stopped: check("submitted", 2, chain("stopped", "stopped_by_person"), review("gui-executor-a-review-2")),
        old: check("submitted", 2, null, review("gui-executor-a-review-1")),
        loose: check("submitted", 2, null, review("gui-executor-a-review-2")),
        stoppedStep: check("submitted", 2, chain("reviewing", "stopped_by_person"), review("gui-executor-a-review-2")),
        looseStates: ["claimed", "running", "validating"].map(s => check("submitted", 2, null, review("gui-executor-a-review-2-3", s))),
        oldRound: check("submitted", 2, chain("waiting_person"), review("gui-executor-a-review-1-3")),
        free: ["submitted", "accepted", "failed", "cancelled", "paused", "needs_changes"].map(s => check(s)),
        idle: check("submitted", 2, null, review("gui-executor-a-review-2", "submitted")),
        side: check("submitted", 2, null, { reviews: "author" }) }));
    """)
    assert out["active"] == ["running"] * 5
    assert out["steps"] == ["chain_active"] * 3
    assert out["warning"] == "chain_active"
    assert out["finished"] is None and out["stopped"] is None and out["old"] is None
    assert out["stoppedStep"] is None and out["oldRound"] is None
    assert out["free"] == [None] * 6
    assert out["loose"] == "chain_active"
    assert out["looseStates"] == ["chain_active"] * 3
    assert out["idle"] is None and out["side"] is None


@needs_node
def test_commands_tokens_quota_and_simple_label():
    out = run(r"""
      ui.setLanguage("en");
      const commands = ["/clear", " /LIMPIAR ", "/clear algo", "/clearx", "hola /clear"].map(m.parseClearCommand);
      const tokens = [0, 1, 31, 1000].map(m.tokensText);
      const quota = m.switchQuotaLine(null, Date.now(), null, "gemini-4-argon");
      const connection = { id: "antigravity_cli", quota: { observed_at: "2026-01-01T00:00:00Z", windows: [
        { group: "Gemini Models", window: "five_hour", used_percent: 25 },
        { group: "Claude and GPT models", window: "five_hour", used_percent: 50 },
        { group: "Gemini Models", window: "weekly", used_percent: 35 },
        { group: "Claude and GPT models", window: "weekly", used_percent: null },
        { group: "Claude and GPT models", window: "weekly", used_percent: 60 }] } };
      // USO-T20: the server says which windows count for each model; `windows` null: all of them.
      const entry = (group) => ({ state: "ok", windows: group && ["five_hour", "weekly"].map((window) => ({ window, group })) });
      connection.model_quota = { "": entry(null), "gemini-4-argon": entry("Gemini Models"), "claude-test": entry("Claude and GPT models"),
        "gpt-oss-120b": entry("Claude and GPT models") };
      const at = Date.parse("2026-01-01T00:01:00Z");
      const line = (model, row = connection) => m.switchQuotaLine(row, at, () => "1 minute ago", model);
      const unmeasured = { ...connection, quota: { ...connection.quota,
        windows: connection.quota.windows.map((item) => ({ ...item, used_percent: null })) } };
      console.log(JSON.stringify({ commands, tokens, quota, gemini: line("gemini-4-argon"), claude: line("claude-test"),
        gpt: line("gpt-oss-120b"), unknown: line(""), other: line("claude-test", { ...connection, id: "claude_cli", model_quota: {} }),
        unmeasured: line("gemini-4-argon", unmeasured),
        simple: m.switchTargetLabel({ appName: "the private pilot", model: "model-x", simple: true }),
        advanced: m.switchTargetLabel({ appName: "the private pilot", model: "model-x", simple: false }) }));
    """)
    assert out["commands"] == [True, True, False, False, False]
    assert out["tokens"] == ["0 tokens", "About 10 tokens", "About 30 tokens", "About 1,000 tokens"]
    assert out["quota"]["lines"] == ["Not available"]
    assert out["unmeasured"]["lines"] == ["Not available"]
    # One line per measured window, in order: Gemini, Claude and GPT, Gemini, Claude and GPT.
    marked = {key: ["used by the chosen model" in line for line in out[key]["lines"]]
              for key in ("gemini", "claude", "gpt", "unknown", "other")}
    assert marked["gemini"] == [True, False, True, False]
    assert marked["claude"] == marked["gpt"] == [False, True, False, True]
    assert marked["unknown"] == marked["other"] == [False] * 4
    assert [figure in line for figure, line in zip(("75", "50", "65", "40"), out["gemini"]["lines"])] == [True] * 4
    assert out["gemini"]["age"] and out["gemini"]["old"] is False
    assert out["simple"] == "the private pilot"
    assert "model-x" in out["advanced"]


@needs_node
def test_all_chat_switch_translations_are_parallel_and_registered():
    out = run(f"""
      const en = (await import({json.dumps((I18N / 'en/chat-switch.js').as_uri())})).default;
      const spanishFile = (await import({json.dumps((I18N / 'es/chat-switch.js').as_uri())})).default;
      // GUI5-T62: the help is in Spanish only here (its English is in help-text-apps.js); test_gui_help.py compares it.
      const es = Object.fromEntries(Object.entries(spanishFile).filter(([key]) => !key.startsWith('help.')));
      ui.setLanguage('en'); const english = ui.t('chat_switch.tokens_note');
      ui.setLanguage('es'); const spanish = ui.t('chat_switch.tokens_note');
      console.log(JSON.stringify({{ keysEn: Object.keys(en), keysEs: Object.keys(es), english, spanish,
        texts: Object.values(en).concat(Object.values(es)) }}));
    """)
    assert sorted(out["keysEn"]) == sorted(out["keysEs"])
    assert len(out["keysEn"]) == len(set(out["keysEn"]))
    assert len(out["keysEn"]) == 73
    assert "read files again" in out["english"] and "volverá a leer archivos" in out["spanish"]
    memory = [text for text in out["texts"] if "remember" in text or "recuerda" in text]
    assert len(memory) == 6 and all("does not remember" in text or "no recuerda" in text for text in memory)
    assert not any(re.search(r"gpt|claude|gemini|opus|sonnet|haiku|codex|copilot|antigravity", text, re.I) for text in out["texts"])


@needs_node
def test_exact_launch_limit_keeps_all_characters():
    out = run(r"""
      const base = m.composeSwitchPrompt({ message: "send", contextText: "", mode: "full" });
      const exact = m.composeSwitchPrompt({ message: "send", contextText: "x".repeat(4000 - base.chars), mode: "full" });
      const over = m.composeSwitchPrompt({ message: "send", contextText: "x".repeat(4001 - base.chars), mode: "full" });
      console.log(JSON.stringify({ exact: [exact.chars, exact.exceeds], over: [over.chars, over.exceeds, over.text.length] }));
    """)
    assert out == {"exact": [4000, False], "over": [4001, True, 4001]}


@needs_node
def test_disabled_full_always_explains_why():
    out = run(r"""
      const result = m.buildContextChoices({ context: { summary: { text: "short", tokens_estimated: 2 },
        full: { text: null, tokens_estimated: 8000 } }, message: "go" });
      console.log(JSON.stringify(result));
    """)
    assert out["selected"] == "summary"
    assert next(row for row in out["choices"] if row["id"] == "full")["reason"] == "full_too_long"


@needs_node
def test_edited_summary_changes_size_and_recommendation():
    out = run(r"""
      const context = { summary: { text: "short", tokens_estimated: 1 }, full: { text: "whole chat", tokens_estimated: 4 } };
      const before = m.buildContextChoices({ context, message: "go" });
      const after = m.buildContextChoices({ context, message: "go", editedSummary: "x".repeat(16) });
      console.log(JSON.stringify({ before: before.selected, after: after.selected,
        beforeTokens: before.choices[0].tokens, afterTokens: after.choices[0].tokens }));
    """)
    assert out == {"before": "summary", "after": "full", "beforeTokens": 1, "afterTokens": 5}


@needs_node
def test_zero_and_nonzero_token_wording_in_spanish():
    out = run(r"""
      ui.setLanguage("es");
      console.log(JSON.stringify([m.tokensText(0), m.tokensText(55), ui.t("chat_switch.tokens_note")]));
    """)
    assert out[0] == "0 tokens" and out[1] == "Unos 60 tokens"
    assert "volverá a leer archivos" in out[2]


@needs_node
def test_review_from_finished_chain_does_not_block_but_new_review_does():
    out = run(r"""
      const chain = { step: "waiting_person", stop: null, reviewer_task_id: "author-review-2" };
      const old = m.switchBlock({ taskState: "submitted", attempt: 2, chain,
        review: { task_id: "author-review-2", state: "running" } });
      const next = m.switchBlock({ taskState: "submitted", attempt: 2, chain,
        review: { task_id: "author-review-2-2", state: "running" } });
      console.log(JSON.stringify([old, next]));
    """)
    assert out == [None, "chain_active"]


@needs_node
def test_a_summary_that_does_not_fit_stays_chosen_and_can_be_shortened():
    """Too long together is said by ``exceeds``: the page never moves the choice to «Nothing» by itself."""
    out = run(r"""
      const context = { summary: { text: "s".repeat(2500), tokens_estimated: 781 }, full: { text: "f".repeat(9000), tokens_estimated: 2812 } };
      const message = "m".repeat(1600);
      const result = m.buildContextChoices({ context, message });
      const reasons = result.choices.map((row) => row.reason).filter(Boolean);
      console.log(JSON.stringify({ result, exceeds: m.composeSwitchPrompt({ message, contextText: context.summary.text, mode: "summary" }).exceeds,
        texts: reasons.map((reason) => ui.t("chat_switch.reason_" + reason) !== "chat_switch.reason_" + reason) }));
    """)
    rows = {row["id"]: row for row in out["result"]["choices"]}
    assert out["exceeds"] is True
    assert out["result"]["selected"] == "summary"
    assert rows["summary"]["disabled"] is False and rows["summary"]["reason"] == ""
    assert rows["full"]["reason"] == "full_too_long"
    assert out["texts"] == [True]


@needs_node
def test_edited_summary_counts_characters_as_the_server_does():
    text = "🧭" * 32
    out = run(f"""
      const context = {{ summary: {{ text: "short", tokens_estimated: 1 }}, full: {{ text: null, tokens_estimated: 9000 }} }};
      console.log(JSON.stringify(m.buildContextChoices({{ context, message: "go", editedSummary: {json.dumps(text)} }}).choices[0].tokens));
    """)
    assert out == estimate_tokens_conservative(text) == 10


@needs_node
def test_an_emptied_summary_leaves_no_separator_in_the_message():
    """The launch trims the whole text, so an empty context also loses the last line break of the separator."""
    out = run(r"""
      const prompt = m.composeSwitchPrompt({ message: "go on", contextText: "", mode: "summary" });
      console.log(JSON.stringify([prompt.text, prompt.text.trim()].map((text) => m.splitLinkedTask(text, { message_chars: prompt.messageChars }))));
    """)
    assert out == [{"message": "go on", "context": ""}] * 2
