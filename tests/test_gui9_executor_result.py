# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The executor tracking card renders summaries and report fields as text."""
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
    """Calls SingleExecutorSession with a launched task (seeded hook state, no DOM) and splits the card's text in two: what
    the person reads and what «Technical details» folds away."""
    js = STATIC / "js"
    source = (js / "new-session.js").read_text(encoding="utf-8")
    source = re.sub(r'from "\./([^"]+)"', lambda m: "from " + json.dumps((js / m.group(1)).as_uri()), source)
    source = source.replace('from "../vendor/htm-preact-standalone.module.js"',
                            "from " + json.dumps((tmp_path / "shim.mjs").as_uri()))
    (tmp_path / "ns.mjs").write_text(source + "\nexport { SingleExecutorSession };\n", encoding="utf-8")
    (tmp_path / "shim.mjs").write_text(f"""
export {{ html }} from {json.dumps((STATIC / 'vendor' / 'htm-preact-standalone.module.js').as_uri())};
let call = 0;
export const useState = (initial) => {{ const seeded = globalThis.__states[call++]; return [seeded === undefined ? initial : seeded, () => {{}}]; }};
export const useEffect = () => {{}};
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
const shown = [], folded = [], opened = [];
const walk = (node, into) => {{
  if (Array.isArray(node)) return node.forEach((child) => walk(child, into));
  if (node === null || node === undefined || typeof node !== "object") {{
    if ((typeof node === "string" || typeof node === "number") && String(node).trim()) into.push(String(node).trim());
    return;
  }}
  if (node.type === "details") {{ opened.push(Boolean(node.props.open)); return walk(node.props.children, folded); }}
  walk(node.props && node.props.children, into);
}};
walk(tree, shown);
console.log(JSON.stringify({{ shown: shown.join(" "), folded: folded.join(" "), opened }}));
"""
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", cwd=tmp_path, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_tracking_names_the_state_in_plain_words_and_folds_the_raw_values(tmp_path, mode):
    # GUI5-T30: the card says «Pide cambios» and «Límite de uso alcanzado»; the raw task.state · task.status, the outcome,
    # the evidence and the notes stay one click away under «Technical details» (open by default only in advanced mode).
    out = render_tracking(tmp_path, mode)
    assert "Estado : Pide cambios" in out["shown"] or "Estado: Pide cambios" in out["shown"]
    assert "Límite de uso alcanzado" in out["shown"]
    for raw in ("needs_changes", "quota_exhausted", "stderr", "failure:"):
        assert raw not in out["shown"], raw
    assert "needs_changes · needs_changes" in out["folded"] and "quota_exhausted" in out["folded"]
    assert "Salida de error:" in out["folded"]
    assert out["opened"] == [mode == "advanced"]


def test_tracking_card_uses_optional_result_and_text_interpolation():
    path = Path(__file__).resolve().parents[1] / "multiagent/gui/static/js/new-session.js"
    source = ui_text(path)
    card = source.split('aria-label="Seguimiento del ejecutor"', 1)[1].split("</section>`,", 1)[0]
    assert "tracking.data?.latest_result && html`" in card
    assert "Respuesta del ejecutor" in card
    assert "<p>${tracking.data.latest_result.summary}</p>" in card
    assert "unsafeHTML" not in card and "innerHTML" not in card
    assert "Último intento" in source and "displayExecutorEvidence" in card
    assert "Salida de error:" in source and "latestAttempt?.notes" in card
    assert "source && session.readable && html`" in card


def test_tracking_card_shows_report_fields_with_read_only_artifacts():
    static = Path(__file__).resolve().parents[1] / "multiagent/gui/static"
    source = ui_text(static / "js/new-session.js")
    shared = (static / "js/text.js").read_text(encoding="utf-8")
    card = source.split('aria-label="Seguimiento del ejecutor"', 1)[1].split("</section>`,", 1)[0]
    assert "ReportCard" in card
    assert "tracking.data.latest_result" in card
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
