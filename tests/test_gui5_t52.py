"""GUI5-T52: visible speaker and topic cues in the single-app chat."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_gui5_t49 import scene
from edge_gate import EDGE, needs_edge
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END


ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "multiagent/gui/static"
JS = STATIC / "js"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_consecutive_app_messages_have_one_name_and_a_topic_change_has_one_heading():
    script = f"""
      import {{ chatMessageSections }} from {json.dumps((JS / 'new-session-model.js').as_uri())};
      const rows = chatMessageSections([
        {{ id: 'person', role: 'user', text: 'Build it' }},
        {{ id: 'one', role: 'bot', appId: 'codex_cli', appName: 'Codex', topic: 'Work' }},
        {{ id: 'two', role: 'bot', appId: 'codex_cli', appName: 'Codex', topic: 'Work' }},
        {{ id: 'three', role: 'bot', appId: 'codex_cli', appName: 'Codex', topic: 'Work' }},
        {{ id: 'review', role: 'bot', appId: 'copilot_cli', appName: 'Copilot', topic: 'Review of WEB-T16' }},
        {{ id: 'again', role: 'bot', appId: 'copilot_cli', appName: 'Copilot', topic: 'Review of WEB-T16' }},
        {{ id: 'ask-fix', role: 'user', text: 'Fix the footer', topic: 'Requested changes' }},
        {{ id: 'fix', role: 'bot', appId: 'codex_cli', appName: 'Codex', topic: 'Requested changes' }}
      ]);
      console.log(JSON.stringify(rows.map(r => [r.id, r.showName, r.topicStart, r.colorKey])));
    """
    run = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == [
        ["person", False, False, ""], ["one", True, False, "codex"],
        ["two", False, False, "codex"], ["three", False, False, "codex"],
        ["review", True, True, "copilot"], ["again", False, False, "copilot"],
        ["ask-fix", False, True, ""], ["fix", True, False, "codex"],
    ]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_reading_topic_uses_the_last_heading_above_the_reading_line():
    script = f"""
      import {{ readingTopicAt }} from {json.dumps((JS / 'new-session-model.js').as_uri())};
      const headings = [{{ textContent: 'Review of Example task', getBoundingClientRect: () => ({{ top: 140 }}) }}];
      const before = readingTopicAt(headings, 'Work on Example task');
      headings[0].getBoundingClientRect = () => ({{ top: 90 }});
      console.log(JSON.stringify([before, readingTopicAt(headings, 'Work on Example task')]));
    """
    run = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == ["Work on Example task", "Review of Example task"]


def test_chat_has_observed_topic_headings_textual_verdict_and_bilingual_labels():
    view = (JS / "new-session.js").read_text(encoding="utf-8")
    css = (STATIC / "new-session.css").read_text(encoding="utf-8")
    assert "IntersectionObserver" in view
    assert "MutationObserver" in view and 'addEventListener("scroll"' not in view
    assert 'class="ns-topic-heading"' in view
    assert 'aria-hidden="true"' in view
    assert "ns-review-verdict" in view
    assert "ns-app-codex" in css and "ns-app-copilot" in css
    assert "ns-app-claude" in css and "ns-app-agy" in css
    assert "prefers-reduced-motion" in css
    assert re.search(r"\.ns-reading \{[^}]*top: var\(--bar-h\)", css)
    assert "}, [messages, initialTopic]);" not in view
    assert "<${ReportCard}" in view
    assert not re.search(r"font-weight:\s*(?:[7-9]00|bold)", css)
    for lang in ("en", "es"):
        words = (STATIC / "i18n" / lang / "new-session.js").read_text(encoding="utf-8")
        for key in ("chat_reading", "chat_review_topic", "chat_changes_topic"):
            assert f'"new_session.{key}"' in words


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_review_keeps_the_work_result_and_labels_the_review_and_its_verdict():
    result = scene(r"""
      twoApps();
      reviewBack("ready");
      api.routes["GET " + REVIEWER_PATH] = () => reply({ ...reviewerStatus(),
        latest_result: { ...reviewerStatus().latest_result, verdict: "ready" } });
      chain = chainOf({ step: "waiting_person", analysis_task_id: ANALYSIS,
        analysis_result: analysisOf("ready") });
      const root = await open({ lang: "es", mode: "simple" });
      await waitUntil(() => Boolean(byClass(root, "ns-review-reviewed")), 5000, "the verdict");
      const log = byClass(root, "ns-chat-log");
      const headings = allElements(log).filter((node) => node.getAttribute("class")?.includes("ns-topic-heading"));
      const verdict = byClass(root, "ns-review-verdict");
      const messageNodes = allElements(log).filter((node) => node.getAttribute("class")?.includes("ns-msg"));
      console.log(JSON.stringify({
        reading: byClass(root, "ns-reading")?.textContent,
        speaker: byClass(root, "ns-speaker")?.textContent,
        speakerOutside: !messageNodes.some((node) => Boolean(byClass(node, "ns-speaker"))),
        headings: headings.map((node) => node.textContent),
        verdict: verdict?.textContent,
        verdictClass: verdict?.getAttribute("class"),
        reviewer: byClass(root, "ns-review-reviewed")?.getAttribute("class"),
        workBubble: messageNodes.find((node) => node.getAttribute("class")?.includes("ns-executor-response"))?.getAttribute("data-app"),
      }));
      render(null, root);
    """)
    assert result["reading"].startswith("Leyendo: Trabajo de ")
    assert result["speaker"] == "Codex"
    assert result["speakerOutside"] is True
    assert len(result["headings"]) == 1 and result["headings"][0].startswith("Revisión de ")
    assert result["verdict"] == "Lista" and "ns-verdict-ready" in result["verdictClass"]
    assert "ns-app-copilot" in result["reviewer"]
    assert result["workBubble"] == "codex"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_reading_only_appears_when_a_topic_changes_and_simple_review_hides_model():
    result = scene(r"""
      twoApps();
      const plainRoot = await open({ lang: "es", mode: "simple" });
      await waitUntil(() => Boolean(byClass(plainRoot, "ns-chat-log")), 5000, "the chat");
      const plainReading = Boolean(byClass(plainRoot, "ns-reading"));
      render(null, plainRoot);
      reviewBack("ready");
      chain = chainOf({ step: "waiting_person", analysis_task_id: ANALYSIS,
        analysis_result: analysisOf("ready") });
      const simple = await open({ lang: "es", mode: "simple" });
      await waitUntil(() => Boolean(byClass(simple, "ns-review-reviewed")), 5000, "simple verdict");
      const simpleText = byClass(simple, "ns-review-reviewed").textContent;
      const reviewReading = Boolean(byClass(simple, "ns-reading"));
      render(null, simple);
      const advanced = await open({ lang: "es", mode: "advanced" });
      await waitUntil(() => Boolean(byClass(advanced, "ns-review-reviewed")), 5000, "advanced verdict");
      console.log(JSON.stringify({ plainReading, reviewReading, simpleText,
        advancedText: byClass(advanced, "ns-review-reviewed").textContent }));
      render(null, advanced);
    """)
    assert result["plainReading"] is False and result["reviewReading"] is True
    assert "Copilot" in result["simpleText"] and "gpt-6-luna" not in result["simpleText"]
    assert "gpt-6-luna" in result["advancedText"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_question_before_review_stays_in_work_and_later_change_starts_a_topic():
    result = scene(r"""
      twoApps();
      reviewBack("needs_changes");
      chain = chainOf({ step: "waiting_person", round: 1, rounds: 2,
        analysis_task_id: ANALYSIS, analysis_result: analysisOf("needs_changes") });
      api.routes["GET " + STATUS_PATH] = () => { const status = statusNow(); return reply({ ...status,
        latest_result: { ...status.latest_result, attempt: 3 }, turns: [
        { by: "person", text: "Build it" },
        { by: "app", attempt: 1, summary: "First answer", outcome: "submitted" },
        { by: "person", text: "Question before review" },
        { by: "app", attempt: 2, summary: "Answer to question", outcome: "submitted" },
        { by: "person", text: "Round 1 of 2, confirmed by the person at 10:30 (event 5)" },
        { by: "app", attempt: 3, summary: "Fix done", outcome: "submitted" }
      ] }); };
      const root = await open({ lang: "es", mode: "simple" });
      await waitUntil(() => Boolean(byClass(root, "ns-review-reviewed")), 5000, "review");
      const chatThread = byClass(root, "ns-thread");
      const children = chatThread.childNodes;
      const rows = [];
      let topic = "";
      for (const node of children) {
        if (node.getAttribute?.("class")?.includes("ns-topic-heading")) topic = node.textContent;
        if (/ns-user|ns-round-note/.test(node.getAttribute?.("class") || "")) rows.push({ text: node.textContent, topic });
      }
      console.log(JSON.stringify(rows));
      render(null, root);
    """)
    assert "Cambios pedidos" not in result[1]["topic"]
    assert "Cambios pedidos" in result[2]["topic"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_requested_changes_start_at_the_first_round_of_the_chain():
    result = scene(r"""
      twoApps();
      reviewBack("needs_changes");
      chain = chainOf({ step: "waiting_person", round: 2, rounds: 2,
        analysis_task_id: ANALYSIS, analysis_result: analysisOf("needs_changes") });
      api.routes["GET " + STATUS_PATH] = () => { const status = statusNow(); return reply({ ...status,
        latest_result: { ...status.latest_result, attempt: 3 }, turns: [
        { by: "person", text: "Build it" },
        { by: "app", attempt: 1, summary: "First answer", outcome: "submitted" },
        { by: "person", text: "Round 1 of 2, confirmed by the person at 10:30 (event 5)" },
        { by: "app", attempt: 2, summary: "First fix", outcome: "submitted" },
        { by: "person", text: "Round 2 of 2, confirmed by the person at 10:30 (event 5)" },
        { by: "app", attempt: 3, summary: "Second fix", outcome: "submitted" }
      ] }); };
      const root = await open({ lang: "es", mode: "simple" });
      await waitUntil(() => Boolean(byClass(root, "ns-review-reviewed")), 5000, "review");
      const rows = [];
      let topic = "";
      let headings = 0;
      for (const node of byClass(root, "ns-thread").childNodes) {
        if (node.getAttribute?.("class")?.includes("ns-topic-heading")) { topic = node.textContent; headings += 1; }
        if (/ns-user|ns-round-note/.test(node.getAttribute?.("class") || "")) rows.push({ text: node.textContent, topic });
      }
      console.log(JSON.stringify({ rows, headings }));
      render(null, root);
    """)
    rows = result["rows"]
    assert "Cambios pedidos" not in rows[0]["topic"]
    assert "Cambios pedidos" in rows[1]["topic"] and "Cambios pedidos" in rows[2]["topic"]
    assert result["headings"] == 1          # one heading for the changes, not one per round


def test_app_colors_have_at_least_three_to_one_contrast_on_both_surfaces():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    palettes = [row for row in re.findall(r":root \{([^}]+)\}", css) if "--ns-codex" in row]
    assert len(palettes) == 2

    def luminance(value):
        channels = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return sum(a * b for a, b in zip(linear, (0.2126, 0.7152, 0.0722)))

    def ratio(a, b):
        light, dark = sorted((luminance(a), luminance(b)), reverse=True)
        return (light + 0.05) / (dark + 0.05)

    for index, palette in enumerate(palettes):
        colors = re.findall(r"--ns-(?:codex|copilot|claude|agy|other): (#[0-9a-f]{6})", palette)
        assert len(colors) == 5
        for color in colors:
            for background in (("#faf9f7", "#ffffff") if index == 0 else ("#1a1a19", "#242422")):
                assert ratio(color, background) >= 3


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@needs_edge
def test_reading_follows_review_and_stays_below_topbar_in_edge(tmp_path):
    markup = """<div class="app"><header class="topbar">Header</header><main class="content"><div class="ns-chat-log">
      <div class="ns-reading">Leyendo: Trabajo de Example task</div><div class="ns-thread">
      """ + "<p>Work</p>" * 80 + """<h4 class="ns-topic-heading">Revisión de Example task</h4>
      <div class="ns-msg ns-bot" data-app="copilot">Review</div>""" + "<p>Review note</p>" * 40 + """</div></div></main></div>"""
    body = f"""
      const {{ readingTopicAt }} = await import({json.dumps((JS / 'new-session-model.js').as_uri())});
      await resize(1280, 720);
      await load({json.dumps(markup)}, ".ns-reading");
      const readingCode = readingTopicAt.toString();
      const label = () => evaluate("(() => {{ const fn = " + readingCode + "; const topic = fn(document.querySelectorAll('.ns-topic-heading'), 'Trabajo de Example task'); document.querySelector('.ns-reading').textContent = 'Leyendo: ' + topic; return document.querySelector('.ns-reading').textContent; }})()");
      const before = await label();
      await evaluate("document.querySelector('.ns-topic-heading').scrollIntoView()");
      const after = await label();
      cases.push(await evaluate(`(() => {{
        const reading = document.querySelector('.ns-reading').getBoundingClientRect();
        const bar = document.querySelector('.topbar').getBoundingClientRect();
        return {{ top: reading.top, barBottom: bar.bottom }};
      }})()`));
      cases[0].before = before; cases[0].after = after;
    """
    run = subprocess.run([NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END,
        str(STATIC / "app.css"), str(STATIC / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env={**os.environ, "MAF_EDGE": "1"})
    assert run.returncode == 0, run.stderr
    measured = json.loads(run.stdout)[0]
    assert measured["before"] == "Leyendo: Trabajo de Example task"
    assert measured["after"] == "Leyendo: Revisión de Example task"
    assert measured["top"] >= measured["barBottom"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@needs_edge
def test_speaker_divider_and_verdict_fit_at_390_pixels_in_edge(tmp_path):
    markup = """<main class="content"><div class="ns"><div class="ns-chat-log"><div class="ns-reading">Leyendo: Revisión de a long example task</div>
      <div class="ns-thread"><h4 class="ns-topic-heading">Revisión de a long example task</h4>
      <span class="ns-speaker" data-app="copilot">Copilot</span><div class="ns-msg ns-bot" data-app="copilot">
      <p class="ns-review-reviewed ns-app-copilot">Copilot revisó: <strong class="ns-review-verdict ns-verdict-ready">Lista</strong></p>
      </div></div></div></div></main>"""
    body = f"""
      await resize(390, 844);
      await load({json.dumps(markup)}, ".ns-review-verdict");
      cases.push(await evaluate(`(() => ({{ pageOverflow: document.documentElement.scrollWidth - innerWidth,
        topicOverflow: document.querySelector('.ns-topic-heading').scrollWidth - document.querySelector('.ns-topic-heading').clientWidth,
        verdictOverflow: document.querySelector('.ns-review-reviewed').scrollWidth - document.querySelector('.ns-review-reviewed').clientWidth }}) )()`));
    """
    run = subprocess.run([NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END,
        str(STATIC / "app.css"), str(STATIC / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env={**os.environ, "MAF_EDGE": "1"})
    assert run.returncode == 0, run.stderr
    measured = json.loads(run.stdout)[0]
    assert all(value <= 0 for value in measured.values())
