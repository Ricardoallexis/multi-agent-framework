# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The executor tracking renders summaries and report fields as text.

GUI5-T39a: the chat is the tracking. The app's bubbles (the status line, then the answer with its report card) are the
messages of the conversation; the card under it keeps the raw values under «Technical details», and in simple mode it is
nothing else."""
from pathlib import Path
import json
import re
import shutil
import subprocess

import pytest

from tests.gui_text import ui_text

NODE = shutil.which("node")
STATIC = Path(__file__).resolve().parents[1] / "multiagent/gui/static"


def render_tracking(tmp_path, mode):
    """Calls SingleExecutorSession with a launched task (seeded hook state, no DOM) and splits its text in three: the chat
    (the messages of the conversation), the rest the person reads, and what «Technical details» folds away."""
    js = STATIC / "js"
    source = (js / "new-session.js").read_text(encoding="utf-8")
    source = re.sub(r'from "\./([^"]+)"', lambda m: "from " + json.dumps((js / m.group(1)).as_uri()), source)
    source = source.replace('from "../vendor/htm-preact-standalone.module.js"',
                            "from " + json.dumps((tmp_path / "shim.mjs").as_uri()))
    (tmp_path / "ns.mjs").write_text(source + "\nexport { SingleExecutorSession };\n", encoding="utf-8")
    (tmp_path / "shim.mjs").write_text(f"""
export {{ html }} from {json.dumps((STATIC / 'vendor' / 'htm-preact-standalone.module.js').as_uri())};
let call = 0;
export const useState = (initial) => {{ const seeded = globalThis.__states[call++]; return [seeded !== undefined ? seeded : typeof initial === "function" ? initial() : initial, () => {{}}]; }};
export const useEffect = () => {{}};
export const useLayoutEffect = () => {{}};
export const useRef = (initial) => ({{ current: initial }});
""", encoding="utf-8")
    script = f"""
Object.defineProperty(globalThis, "navigator", {{value: {{language: "es-MX"}}, configurable: true}});
const {{ setCurrentMode }} = await import({json.dumps((js / 'gui-mode.js').as_uri())});
setCurrentMode({json.dumps(mode)});
const attempt = {{outcome: "quota_exhausted", failure_kind: "quota", evidence: "stderr: raw", notes: ["failure:quota"]}};
globalThis.__states = {{8: {{task_id: "t1", launch: {{outcome: "started"}}}},
  9: {{data: {{task: {{state: "needs_changes", status: "needs_changes", attempts: [attempt], sessions: []}}}}, error: null}}}};
const mod = await import({json.dumps((tmp_path / 'ns.mjs').as_uri())});
const tree = mod.SingleExecutorSession({{token: "t", mock: false, connections: {{connections: []}},
  task: "do it", onTaskChange() {{}}, projects: [], onProject() {{}}, onMode() {{}}, onForm() {{}}, onBack() {{}}}});
const chat = [], shown = [], folded = [], opened = [];
const walk = (node, into) => {{
  if (Array.isArray(node)) return node.forEach((child) => walk(child, into));
  if (node === null || node === undefined || typeof node !== "object") {{
    if ((typeof node === "string" || typeof node === "number") && String(node).trim()) into.push(String(node).trim());
    return;
  }}
  if (node.type === "details") {{ opened.push(Boolean(node.props.open)); return walk(node.props.children, folded); }}
  if (node.props && Array.isArray(node.props.messages)) {{
    node.props.messages.forEach((message) => {{ if (message.role !== "user") walk([message.body, message.text], chat); }});
  }}
  walk(node.props && node.props.children, into);
}};
walk(tree, shown);
console.log(JSON.stringify({{ chat: chat.join(" "), shown: shown.join(" "), folded: folded.join(" "), opened }}));
"""
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", cwd=tmp_path, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_tracking_names_the_state_in_plain_words_and_folds_the_raw_values(tmp_path, mode):
    # GUI5-T30: plain words outside, raw values folded. GUI5-T39a: the plain words are first the app's bubble in the chat
    # (today's failure sentence); advanced mode has «Pide cambios» and «Límite de uso alcanzado» in the card, and simple mode
    # keeps them as a small bubble under it. The evidence and the notes stay one click away under «Technical details».
    # GUI5-T77: those details use the same plain words, never the raw codes, and stay folded in both modes once the task ended.
    out = render_tracking(tmp_path, mode)
    assert out["chat"].startswith("Se alcanzó el límite de uso.")
    if mode == "advanced":
        assert out["chat"] == "Se alcanzó el límite de uso."
        assert "Estado : Pide cambios" in out["shown"] or "Estado: Pide cambios" in out["shown"]
        assert "Límite de uso alcanzado" in out["shown"]
    else:
        assert "Estado : Pide cambios" in out["chat"] or "Estado: Pide cambios" in out["chat"]
        assert "Límite de uso alcanzado" in out["chat"]
        assert "Pide cambios" not in out["shown"] and "Límite de uso alcanzado" not in out["shown"]
    for raw in ("needs_changes", "quota_exhausted", "stderr", "failure:"):
        assert raw not in out["shown"] and raw not in out["chat"], raw
    assert "needs_changes" not in out["folded"] and "quota_exhausted" not in out["folded"]
    assert "Pide cambios" in out["folded"] and "Límite de uso alcanzado" in out["folded"]
    assert "Salida de error:" in out["folded"]
    assert out["opened"] == [False]


def _answer_and_card(source: str) -> tuple[str, str]:
    """The answer bubble's code and the tracking card's markup (GUI5-T39a)."""
    # Other functions of the file have an answer of their own, before or after: take the one that draws the bubble.
    answers = (source[start.end():].split("return html`", 1)[0] for start in re.finditer("const answer = ", source))
    answer = next(code for code in answers if code.startswith("tracking.") and 'className: "ns-executor-response"' in code)
    card = source.split('aria-label="Seguimiento de la app"', 1)[1].split("<${SessionBox}", 1)[0]
    return answer, card


def test_tracking_card_uses_optional_result_and_text_interpolation():
    # GUI5-T39a: the answer is a bubble of the app under the status bubble, only when there is a result, as text.
    path = Path(__file__).resolve().parents[1] / "multiagent/gui/static/js/new-session.js"
    source = ui_text(path)
    answer, card = _answer_and_card(source)
    assert answer.startswith("tracking.data?.latest_result || null;") and "if (answer) {" in answer
    assert 'className: "ns-executor-response"' in answer
    assert "<p>${answer.summary}</p>" in answer
    assert "unsafeHTML" not in answer + card and "innerHTML" not in answer + card
    assert "Último intento" in source and "displayExecutorEvidence" in card
    assert "Salida de error:" in source and "latestAttempt?.notes" in card
    assert "source && session.readable && html`" in card


def test_tracking_card_shows_report_fields_with_read_only_artifacts():
    static = Path(__file__).resolve().parents[1] / "multiagent/gui/static"
    source = ui_text(static / "js/new-session.js")
    shared = (static / "js/text.js").read_text(encoding="utf-8")
    answer, _card = _answer_and_card(source)
    assert "<${ReportCard} key=${answer.ref} result=${answer} token=${token} asking=${questionBatch.asked} />" in answer
    assert re.search(r'import\s*\{[^}]*\breportArtifactUrl\b[^}]*\}\s*from\s*"\./text\.js";', source)
    assert "function reportArtifactUrl" not in source
    assert "reportArtifactUrl(path, result.task_id)" in source
    assert "export function reportArtifactUrl" in shared
    assert "encodeURIComponent(path)" in shared and "encodeURIComponent(taskId)" in shared
    assert "length=1048576" in shared
    assert 'result.task_id' in source and 'artifact.encoding !== "utf-8"' in source
    for field in ("verdict", "risks", "usage", "paths"):
        assert "result?." + field in source
    assert "${viewer.content}" in source
    # Each path row has its own help ids, as other repeated controls do (scope).
    assert 'helpFor("chat.executor_launch", { scope: "report-" + index })' in source
    assert '<${Help} topic="chat.executor_launch" scope=${"report-" + index} compact=${true} />' in source
    assert "unsafeHTML" not in source and "innerHTML" not in source
    assert "unsafeHTML" not in shared and "innerHTML" not in shared


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize(
    "rel_path",
    [
        "js/text.js",
        "js/new-session.js",
        "extensions/project/model.js",
        "extensions/project/parts.js",
    ],
)
def test_node_checks_report_artifact_scripts(rel_path):
    target = Path(__file__).resolve().parents[1] / "multiagent/gui/static" / rel_path
    result = subprocess.run([NODE, "--check", str(target)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
