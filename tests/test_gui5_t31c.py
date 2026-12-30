# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T31c: one shared app-name map, plain reasons for apps, app names in «Aprobaciones» and plain waiting cards in simple mode.

The pure helpers run in Node (skipped without it). The advanced mode shows what it showed before."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
EXT = STATIC_DIR / "extensions"
JS = STATIC_DIR / "js"

TECHNICAL_REASONS = (
    "notice_not_accepted", "session_unverifiable", "reachability_unknown", "tls_certificate",
    "version_check_failed", "status_unknown", "quota_below_pause_floor", "quota_below_launch_floor",
)


def uri(path):
    return json.dumps(path.as_uri())


def run_node(script: str):
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8",
                            cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def lang(code: str) -> str:
    return f'Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "{code}" }}, configurable: true }});'


def apps_script(code: str, language: str = "en-US") -> str:
    return f"""
      {lang(language)}
      const m = await import({uri(EXT / "apps" / "model.js")});
      await import({uri(EXT / "apps" / "i18n.js")});
      const row = (reason, id = "antigravity_cli") => ({{ id, available: false, installed: true, enabled: true, reason }});
      const entry = (reason, mode) => m.buildAppsView({{ connections: [row(reason)] }}, null, mode, null).executors[0];
      {code}
    """


@needs_node
def test_session_and_executor_ids_share_one_name():
    out = run_node(f"""
      {lang("en-US")}
      const n = await import({uri(JS / "app-names.js")});
      const ids = ["copilot", "copilot_cli", "claude", "claude_cli", "codex", "codex_cli", "codex_acp", "antigravity", "antigravity_cli",
                   "agy", "gemini", "openai", "ollama", "COPILOT_CLI", " copilot "];
      console.log(JSON.stringify(Object.fromEntries(ids.map((id) => [id, n.appName(id)]))));
    """)
    assert out["copilot"] == out["copilot_cli"] == out["COPILOT_CLI"] == out[" copilot "] == "Copilot"
    assert out["claude"] == out["claude_cli"] == "Claude"
    assert out["codex"] == out["codex_cli"] == out["codex_acp"] == "Codex"
    assert out["antigravity"] == out["antigravity_cli"] == out["agy"] == "Antigravity"
    assert (out["gemini"], out["openai"], out["ollama"]) == ("Gemini", "OpenAI", "Ollama")


@needs_node
@pytest.mark.parametrize("code,expected", [("en-US", "Another app"), ("es-MX", "Otra app")])
def test_unknown_app_id_gets_plain_fallback_never_raw_id(code, expected):
    out = run_node(f"""
      {lang(code)}
      const n = await import({uri(JS / "app-names.js")});
      const unknown = ["acme_cli_9", "", null, undefined, 42, "fixture"];
      console.log(JSON.stringify({{ names: unknown.map((id) => n.appName(id)), known: unknown.map((id) => n.knownAppName(id)) }}));
    """)
    assert out["names"] == [expected] * 6
    assert out["known"] == [""] * 6


@needs_node
def test_app_label_approvals_and_offices_use_the_shared_map():
    out = run_node(f"""
      {lang("en-US")}
      const n = await import({uri(JS / "app-names.js")});
      const side = await import({uri(JS / "sidebar-model.js")});
      const off = await import({uri(EXT / "offices" / "model.js")});
      await import({uri(EXT / "offices" / "i18n.js")});
      const ap = await import({uri(EXT / "approvals" / "model.js")});
      console.log(JSON.stringify({{
        label: ["copilot", "copilot_cli", "claude_cli"].map(side.appLabel),
        offices: ["copilot:x", "gemini-pro", "gpt-6", "ollama:l", "claude-opus", "zzz"].map(off.appNameFromModel),
        dest: ap.formatDestination({{ executor_id: "copilot_cli", model: "gpt-6-luna" }}, "simple"),
        shared: n.appName("copilot"),
      }}));
    """)
    assert out["label"] == ["Copilot", "Copilot", "Claude"]
    assert out["offices"] == ["Copilot", "Gemini", "OpenAI", "Ollama", "Claude", ""]
    assert out["dest"] == out["shared"] + " · gpt-6-luna"


def test_no_duplicate_name_table_remains():
    offices = (EXT / "offices" / "model.js").read_text(encoding="utf-8")
    sidebar = (JS / "sidebar-model.js").read_text(encoding="utf-8")
    apps = (EXT / "apps" / "model.js").read_text(encoding="utf-8")
    assert "PROVIDER_NAMES" not in offices and "SESSION_APPS" not in offices
    assert not re.search(r'label:\s*"(Claude|Codex|Copilot)"', sidebar)
    assert not re.search(r'(gemini|openai|ollama):\s*"(Gemini|OpenAI|Ollama)"', apps)


@needs_node
def test_known_technical_reasons_have_simple_text():
    out = run_node(apps_script(f"""
      const reasons = {json.dumps(list(TECHNICAL_REASONS))};
      const simple = Object.fromEntries(reasons.map((r) => [r, entry(r, "simple").reasonText]));
      const advanced = Object.fromEntries(reasons.map((r) => [r, entry(r, "advanced").reasonText]));
      console.log(JSON.stringify({{ simple, advanced }}));
    """))
    assert out["simple"]["notice_not_accepted"] == "Open Antigravity once and accept its notice."
    assert out["simple"]["reachability_unknown"] == "We can't check this without using your quota. Try it from a chat."
    for reason in TECHNICAL_REASONS:
        assert out["simple"][reason] and out["simple"][reason] != out["advanced"][reason], reason
        assert reason not in out["simple"][reason]
    assert out["advanced"]["notice_not_accepted"] == "The Antigravity notice has not been accepted."


@needs_node
@pytest.mark.parametrize("code,expected", [("en-US", "Not available right now."), ("es-MX", "No disponible ahora.")])
def test_unknown_reason_never_raw_in_simple(code, expected):
    out = run_node(apps_script("""
      console.log(JSON.stringify({ simple: entry("weird_server_code_7", "simple").reasonText, empty: entry(undefined, "simple").reasonText }));
    """, code))
    assert out["simple"] == expected and out["empty"] == expected


@needs_node
def test_reason_advanced_unchanged():
    out = run_node(apps_script("""
      console.log(JSON.stringify({ unknown: entry("weird_server_code_7", "advanced").reasonText,
        known: entry("not_installed", "advanced").reasonText, simpleKnown: entry("not_installed", "simple").reasonText }));
    """))
    assert out["unknown"] == "weird_server_code_7"
    assert out["known"] == "Not installed." and out["simpleKnown"] == "Not installed."


@needs_node
def test_destination_simple_uses_app_name():
    out = run_node(f"""
      {lang("en-US")}
      const ap = await import({uri(EXT / "approvals" / "model.js")});
      const d = (x) => ap.formatDestination(x, "simple");
      console.log(JSON.stringify({{
        executor: d({{ executor_id: "copilot_cli", model: "gpt-6-luna" }}),
        session: d({{ executor: "copilot", model: "m" }}),
        bare: d({{ executor_id: "codex_cli" }}),
        unknown: d({{ executor_id: "acme_cli_9", model: "m" }}),
        provider: d({{ provider: "gemini", model: "g-1" }}),
        card: ap.describeApproval({{ id: "a", kind: "secret_send", destination: {{ executor_id: "copilot_cli", model: "m" }} }}, "simple").destination,
        text: d("codex_cli"), host: d("api.example.com"),
      }}));
    """)
    assert out["executor"] == "Copilot · gpt-6-luna" and out["session"] == "Copilot · m"
    assert out["bare"] == "Codex"
    assert out["unknown"] == "Another app · m" and "acme" not in out["unknown"]
    assert out["provider"] == "Gemini · g-1"
    assert out["card"] == "Copilot · m"
    assert out["text"] == "Codex" and out["host"] == "api.example.com"


@needs_node
def test_destination_advanced_unchanged():
    out = run_node(f"""
      {lang("en-US")}
      const ap = await import({uri(EXT / "approvals" / "model.js")});
      console.log(JSON.stringify({{
        executor: ap.formatDestination({{ executor_id: "copilot_cli", model: "gpt-6-luna" }}),
        advanced: ap.formatDestination({{ executor_id: "copilot_cli", model: "gpt-6-luna" }}, "advanced"),
        provider: ap.formatDestination({{ provider: "gemini", model: "g-1" }}),
        card: ap.describeApproval({{ id: "a", kind: "secret_send", destination: {{ executor_id: "copilot_cli", model: "m" }} }}).destination,
      }}));
    """)
    assert out["executor"] == out["advanced"] == "copilot_cli · gpt-6-luna"
    assert out["provider"] == "gemini · g-1" and out["card"] == "copilot_cli · m"


@needs_node
@pytest.mark.parametrize("code,untitled,waiting", [("en-US", "Untitled task", "Waiting"), ("es-MX", "Tarea sin título", "En espera")])
def test_waiting_card_simple_hides_id_and_raw_state(code, untitled, waiting):
    out = run_node(f"""
      {lang(code)}
      const w = await import({uri(EXT / "task_waiting" / "model.js")});
      await import({uri(EXT / "task_waiting" / "i18n.js")});
      const task = (extra) => ({{ id: "ORQ-T99", title: "Write the report", state: "blocked_raw", ...extra }});
      console.log(JSON.stringify({{
        simple: w.waitingTaskText(task({{}}), "simple"),
        noTitle: w.waitingTaskText(task({{ title: "  " }}), "simple"),
        labelled: w.waitingTaskText(task({{ label: {{ text: "Ready" }} }}), "simple"),
        advanced: w.waitingTaskText(task({{}}), "advanced"),
        advancedLabel: w.waitingTaskText(task({{ label: {{ text: "Ready" }} }}), "advanced"),
        advancedNoTitle: w.waitingTaskText(task({{ title: "" }}), "advanced"),
      }}));
    """)
    assert out["simple"] == {"title": "Write the report", "state": waiting}
    assert out["noTitle"]["title"] == untitled and "ORQ" not in out["noTitle"]["title"]
    assert out["labelled"]["state"] == "Ready"
    assert out["advanced"] == {"title": "ORQ-T99 · Write the report", "state": "blocked_raw"}
    assert out["advancedLabel"]["state"] == "Ready"
    assert out["advancedNoTitle"]["title"] == "ORQ-T99 · ORQ-T99"


def keys_of(path, block):
    text = path.read_text(encoding="utf-8")
    start = text.index(f"const {block} = {{")
    end = text.index("\n};", start)
    return set(re.findall(r'^\s*"([^"]+)":', text[start:end], re.M))


def test_new_keys_in_en_and_es():
    apps = EXT / "apps" / "i18n.js"
    waiting = EXT / "task_waiting" / "i18n.js"
    new_apps = {f"ext.apps.reason_simple.{r}" for r in (*TECHNICAL_REASONS, "unknown")}
    assert new_apps <= keys_of(apps, "en") and new_apps <= keys_of(apps, "es")
    new_waiting = {"ext.task_waiting.untitled", "ext.task_waiting.state_waiting"}
    assert new_waiting <= keys_of(waiting, "en") and new_waiting <= keys_of(waiting, "es")
    shell = {"app.name.unknown"}
    for language in ("en", "es"):
        assert shell <= set(re.findall(r'^\s*"([^"]+)":', (STATIC_DIR / "i18n" / language / "shell.js").read_text(encoding="utf-8"), re.M))


@needs_node
@pytest.mark.parametrize("language,plain", [("en-US", "a task group"), ("es-ES", "un grupo de tareas")])
def test_group_destination_simple_never_shows_the_group_id(language, plain):
    out = run_node(f"""
      {lang(language)}
      const ap = await import({uri(EXT / "approvals" / "model.js")});
      const view = (mode, title) => ap.describeApproval({{ id: "g", kind: "group_authorize", destination: {{ group_id: "grp-secret-42" }},
        location: title ? {{ title, tasks: 2 }} : {{ tasks: 2 }} }}, mode);
      console.log(JSON.stringify({{
        titled: view("simple", "Weekly report").destination, bare: view("simple").destination,
        bareTitle: view("simple").title, advTitled: view("advanced", "Weekly report").destination,
        advBare: view("advanced").destination, advBareTitle: view("advanced").title,
      }}));
    """)
    assert out["titled"] == "Weekly report" and out["bare"] == plain
    assert "grp-secret-42" not in out["bare"] and "grp-secret-42" not in out["bareTitle"]
    assert "grp-secret-42" in out["advTitled"] and "grp-secret-42" in out["advBare"] and "grp-secret-42" in out["advBareTitle"]


@needs_node
def test_sidebar_app_label_hides_raw_id_only_in_simple_mode():
    out = run_node(f"""
      {lang("en-US")}
      const side = await import({uri(JS / "sidebar-model.js")});
      const ids = ["claude", "workflow", "framework", "zzz_internal"];
      console.log(JSON.stringify({{ simple: ids.map((id) => side.appLabel(id, "simple")), advanced: ids.map((id) => side.appLabel(id, "advanced")) }}));
    """)
    assert out["simple"][0] == "Claude" and out["simple"][2:] == ["Framework", "Another app"]
    assert out["advanced"][0] == "Claude" and out["advanced"][2:] == ["framework", "zzz_internal"]
