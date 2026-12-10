# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T31b: offices, floor plan, project, ACP start, «Contexto» and environment budgets show no internal id in simple mode.

The pure helpers run in Node (skipped without it). The advanced mode shows what it showed before."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
EXT = STATIC_DIR / "extensions"
JS = STATIC_DIR / "js"


def uri(path):
    return json.dumps(path.as_uri())


def run_node(script: str):
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8",
                            cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def lang(code: str) -> str:
    return f'Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "{code}" }}, configurable: true }});'


@needs_node
def test_member_line_simple_shows_app_name():
    out = run_node(f"""
      {lang("en-US")}
      const m = await import({uri(EXT / "offices" / "model.js")});
      await import({uri(EXT / "offices" / "i18n.js")});
      const line = (worker) => m.memberLine({{ kind: "agent", name: "Writer", worker }}, "simple");
      console.log(JSON.stringify({{
        ollama: line("ollama:llama3"), gemini: line("gemini-pro"), copilot: line("copilot:gpt-6-luna"), claude: line("claude-opus"),
        gpt: line("gpt-6-luna"),
        unknown: line("acme-secret-model-7"), fixture: line("fixture"), external: line("external:output"),
        noWorker: m.memberLine({{ kind: "agent", name: "local_default", worker: "—" }}, "simple"),
        person: m.memberLine({{ kind: "person", name: "Ana" }}, "simple"),
      }}));
    """)
    assert out["ollama"] == "Working with Ollama"
    assert out["gemini"] == "Working with Gemini"
    assert out["copilot"] == "Working with Copilot"
    assert out["claude"] == "Working with Claude"
    assert out["gpt"] == "Working with OpenAI"
    # The fallback is a plain label, never the raw id.
    for key in ("unknown", "fixture", "external"):
        assert out[key] == "Working", key
    assert out["noWorker"] == "Agent" and "local_default" not in out["noWorker"]
    assert out["person"] == "Person: Ana"


@needs_node
def test_member_line_fallback_is_plain_label_in_spanish():
    out = run_node(f"""
      {lang("es-MX")}
      const m = await import({uri(EXT / "offices" / "model.js")});
      await import({uri(EXT / "offices" / "i18n.js")});
      console.log(JSON.stringify({{
        known: m.memberLine({{ kind: "agent", worker: "ollama:llama3" }}, "simple"),
        unknown: m.memberLine({{ kind: "agent", worker: "acme-secret-model-7" }}, "simple"),
        app: [m.appNameFromModel("ollama:x"), m.appNameFromModel("zzz"), m.appNameFromModel(""), m.appNameFromModel(null), m.appNameFromModel("123")],
      }}));
    """)
    assert out["known"] == "Trabaja con Ollama"
    assert out["unknown"] == "Trabajando"
    assert out["app"] == ["Ollama", "", "", "", ""]


@needs_node
def test_member_line_advanced_unchanged():
    out = run_node(f"""
      {lang("en-US")}
      const m = await import({uri(EXT / "offices" / "model.js")});
      await import({uri(EXT / "offices" / "i18n.js")});
      console.log(JSON.stringify({{
        worker: m.memberLine({{ kind: "agent", worker: "step_model_id" }}, "advanced"),
        implicit: m.memberLine({{ kind: "agent", worker: "step_model_id" }}),
        fallback: m.memberLine({{ kind: "agent", name: "local_default" }}, "advanced"),
        rowsSimple: m.officeRows({{ orchestrator: {{}}, areas: [{{ id: "a", members: [{{ id: "m", worker: "ollama:x" }}] }}] }}, null, "simple")
          .filter((row) => row.kind === "member").map((row) => row.line),
        rowsAdvanced: m.officeRows({{ orchestrator: {{}}, areas: [{{ id: "a", members: [{{ id: "m", worker: "ollama:x" }}] }}] }}, null)
          .filter((row) => row.kind === "member").map((row) => row.line),
      }}));
    """)
    assert out["worker"] == "Model: step_model_id" and out["implicit"] == "Model: step_model_id"
    assert out["fallback"] == "Model: local_default"
    assert out["rowsSimple"] == ["Working with Ollama"]
    assert out["rowsAdvanced"] == ["Model: ollama:x"]


@needs_node
def test_unnamed_office_simple():
    out = run_node(f"""
      {lang("en-US")}
      const f = await import({uri(EXT / "floor_plan" / "index.js")});
      const en = {{
        simple: f.officeLabel({{ id: "office-123" }}, "", "simple"),
        simpleBlank: f.officeLabel({{ id: "office-123", name: "  " }}, "", "simple"),
        simpleNoScene: f.officeLabel(null, "route-id", "simple"),
        named: f.officeLabel({{ id: "office-123", name: "Front desk" }}, "", "simple"),
        advanced: f.officeLabel({{ id: "office-123" }}, "", "advanced"),
        advancedRoute: f.officeLabel(null, "route-id", "advanced"),
        advancedNamed: f.officeLabel({{ id: "office-123", name: "Front desk" }}),
      }};
      Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "es-MX" }}, configurable: true }});
      console.log(JSON.stringify({{ ...en, es: f.officeLabel({{ id: "office-123" }}, "", "simple") }}));
    """)
    assert out["simple"] == out["simpleBlank"] == out["simpleNoScene"] == "Unnamed office"
    assert out["named"] == "Front desk" and out["advancedNamed"] == "Front desk"
    assert out["advanced"] == "office-123" and out["advancedRoute"] == "route-id"
    assert out["es"] == "Oficina sin nombre"


@needs_node
def test_project_task_row_simple_hides_id():
    out = run_node(f"""
      {lang("en-US")}
      const p = await import({uri(EXT / "project" / "parts.js")});
      await import({uri(EXT / "project" / "i18n.js")});
      const project = {{ id: "proj" }};
      const task = {{ id: "proj-T07", due_at: "2026-12-20", assignee: "ana", assignee_info: {{ name: "Ana" }} }};
      console.log(JSON.stringify({{
        simple: p.taskMetaLine(task, project, "simple"),
        advanced: p.taskMetaLine(task, project, "advanced"),
        implicit: p.taskMetaLine(task, project),
      }}));
    """)
    assert "T07" not in out["simple"] and "proj" not in out["simple"]
    assert out["advanced"].startswith("T07 · ") and out["implicit"] == out["advanced"]
    assert out["advanced"].split(" · ", 1)[1] == out["simple"]
    assert out["simple"].count(" · ") == 1


@needs_node
def test_project_detail_simple_hides_id_row():
    out = run_node(f"""
      {lang("en-US")}
      const p = await import({uri(EXT / "project" / "parts.js")});
      await import({uri(EXT / "project" / "i18n.js")});
      const project = {{ id: "proj" }};
      const task = {{ id: "proj-T07" }};
      console.log(JSON.stringify({{
        simple: p.taskIdFact(task, project, "simple"), advanced: p.taskIdFact(task, project, "advanced"), implicit: p.taskIdFact(task, project),
      }}));
    """)
    assert out["simple"] is None
    assert out["advanced"] == {"label": "ID", "value": "T07"} and out["implicit"] == out["advanced"]


@needs_node
def test_acp_start_simple_no_code():
    out = run_node(f"""
      {lang("en-US")}
      const thread = await import({uri(JS / "thread.js")});
      const flat = (n) => {{
        if (n === null || n === undefined || typeof n === "boolean") return {{ text: "", tags: [], title: null }};
        if (Array.isArray(n)) return n.map(flat).reduce((a, b) => ({{ text: a.text + b.text, tags: [...a.tags, ...b.tags], title: a.title || b.title }}), {{ text: "", tags: [], title: null }});
        if (typeof n !== "object") return {{ text: String(n), tags: [], title: null }};
        const inner = flat(n.props && n.props.children);
        return {{ text: inner.text, tags: [String(n.type), ...inner.tags], title: (n.props && n.props.title) || inner.title }};
      }};
      const bundle = "C:\\\\Users\\\\person\\\\offices\\\\front-desk";
      console.log(JSON.stringify({{
        simple: flat(thread.AcpArea({{ bundle, mode: "simple" }})),
        advanced: flat(thread.AcpArea({{ bundle, mode: "advanced" }})),
      }}));
    """)
    assert out["simple"]["text"] == "Working in the folder front-desk"
    assert "code" not in out["simple"]["tags"]
    assert out["simple"]["title"] == "C:\\Users\\person\\offices\\front-desk"
    assert "code" in out["advanced"]["tags"] and "C:\\Users\\person\\offices\\front-desk" in out["advanced"]["text"]


@needs_node
def test_context_where_simple_folder_name():
    out = run_node(f"""
      {lang("en-US")}
      const w = await import({uri(JS / "context-where.js")});
      const session = {{ kind: "session", sessionId: "claude:s1" }};
      const data = (cwd) => ({{ summary: {{ cwd }} }});
      console.log(JSON.stringify({{
        simple: w.contextWhere(session, data("D:\\\\work\\\\repo"), "simple"),
        posix: w.contextWhere(session, data("/home/ana/project/"), "simple"),
        advanced: w.contextWhere(session, data("D:\\\\work\\\\repo"), "advanced"),
        implicit: w.contextWhere(session, data("D:\\\\work\\\\repo")),
        none: w.contextWhere(session, data(""), "simple"),
        names: [w.folderName("a/b/c"), w.folderName("C:\\\\x\\\\y\\\\"), w.folderName("single"), w.folderName(""), w.folderName(null)],
      }}));
    """)
    assert out["simple"][1] == {"label": "Work folder", "value": "repo", "title": "D:\\work\\repo"}
    assert out["posix"][1]["value"] == "project" and out["posix"][1]["title"] == "/home/ana/project/"
    assert out["advanced"][1] == {"label": "Work folder", "value": "D:\\work\\repo"} and out["implicit"] == out["advanced"]
    assert len(out["none"]) == 1
    assert out["names"] == ["c", "y", "single", "", ""]


@needs_node
def test_env_budget_simple_no_id():
    out = run_node(f"""
      {lang("en-US")}
      const u = await import({uri(JS / "usage.js")});
      const budget = {{ id: "team-secret-budget", scope: "month", amount: 20, mode: "cut" }};
      const en = {{
        simple: u.budgetLine(budget, "simple"),
        project: u.budgetLine({{ ...budget, scope: "project" }}, "simple"),
        odd: u.budgetLine({{ ...budget, scope: "weird" }}, "simple"),
        advanced: u.budgetLine(budget, "advanced"),
        implicit: u.budgetLine(budget),
      }};
      Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "es-MX" }}, configurable: true }});
      console.log(JSON.stringify({{ ...en, es: u.budgetLine(budget, "simple") }}));
    """)
    assert "team-secret-budget" not in out["simple"] and out["simple"].startswith("Monthly · ") and out["simple"].endswith(" · Cut")
    assert out["project"].startswith("Project · ") and out["odd"].startswith("Budget · ") and "weird" not in out["odd"]
    assert out["advanced"].startswith("team-secret-budget · month · ") and out["implicit"] == out["advanced"]
    assert out["es"].startswith("Mensual · ") and out["es"].endswith(" · Cortar")


def test_new_keys_exist_in_english_and_spanish():
    pairs = {
        ("extensions/offices/i18n.js",): ("ext.offices.member.worker_app", "ext.offices.member.working"),
        ("extensions/floor_plan/i18n.js",): ("ext.floor_plan.unnamed_office",),
    }
    for (rel,), keys in pairs.items():
        text = (STATIC_DIR / rel).read_text(encoding="utf-8")
        for key in keys:
            assert text.count(f'"{key}":') == 2, (rel, key)   # one in the English dictionary, one in the Spanish one
    for key in ("thread.acp.start.folder",):
        for code in ("en", "es"):
            assert f'"{key}":' in (STATIC_DIR / "i18n" / code / "thread.js").read_text(encoding="utf-8"), (code, key)
    for key in ("month", "project", "run", "other"):
        for code in ("en", "es"):
            assert f'"usage.budget.scope.{key}":' in (STATIC_DIR / "i18n" / code / "usage.js").read_text(encoding="utf-8"), (code, key)
