# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SES-T02: pure connection picker, agy composer capability and supervised continuity."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from multiagent.executors.antigravity import AntigravityAdapter, NOTICE_ID
from multiagent.executors.registry import ExecutorRegistry
from tests.gui_text import ui_text
from tests.test_gui9_launch import DOM_PRELUDE
from multiagent.gui import STATIC_DIR, continuity_api
from multiagent.routing.executor_capabilities import validate_executor_config
from multiagent.services.executors import ExecutorServices
from multiagent.services.handoff import Candidate, SUBSCRIPTION_SURFACES

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
ROOT = Path(__file__).resolve().parents[1]


def run_node(script: str, data: dict) -> dict:
    prelude = (
        "Object.defineProperty(globalThis, 'navigator', {value: {language: 'es-MX'}, configurable: true});\n"
        f'const m = await import({json.dumps((JS / "model-picker-model.js").as_uri())});\n'
        "globalThis.fetch = () => { throw new Error('pure model must not use network'); };\n"
        "const DATA = JSON.parse(process.env.DATA);\n"
    )
    result = subprocess.run([NODE, "--input-type=module", "-e", prelude + script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, env={**os.environ, "DATA": json.dumps(data)})
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_only_enabled_connected_choices_can_be_selected():
    data = {"connections": [
        {"id": "ollama", "enabled": True, "available": True, "checked_at": "2026-11-19T01:00:00Z"},
        {"id": "gemini", "enabled": True, "available": False, "reason": "reachability_unknown"},
        {"id": "codex_cli", "enabled": False, "available": True, "missing_step": "enable"},
        {"id": "claude_cli", "enabled": True, "available": True, "quota": {
            "status": "ok", "windows": [{"window": "weekly", "used_percent": 40, "resets_at": "2026-11-25"}]}},
    ]}
    result = run_node("console.log(JSON.stringify({picker:m.buildModelPicker(DATA,'codex_cli'), "
                      "ollama:m.buildModelPicker(DATA,'ollama').selectedId}))", data)
    picker = result["picker"]
    assert [item["id"] for item in picker["models"]] == ["ollama"]
    assert [item["id"] for item in picker["executors"]] == ["claude_cli"]
    assert [item["id"] for item in picker["disconnected"]] == ["gemini", "codex_cli"]
    assert picker["selectedId"] is None and result["ollama"] == "ollama"
    assert picker["models"][0]["checkedAt"] == "2026-11-19T01:00:00Z"
    assert "40 %" in picker["executors"][0]["quota"][0]
    assert picker["disconnected"][1]["reason"] == "Falta habilitarlo."


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_agy_quota_floor_disables_choice_with_notice_and_empty_state():
    data = {"connections": [{"id": "antigravity_cli", "enabled": True, "available": False,
                             "reason": "quota_below_launch_floor", "checked_at": "2026-11-19T01:00:00Z",
                             "quota": {"windows": [{"window": "weekly", "used_percent": 90}]}}]}
    picker = run_node("console.log(JSON.stringify(m.buildModelPicker(DATA,'antigravity_cli')))", data)
    assert picker["empty"] and picker["selectedId"] is None
    assert picker["disconnected"][0]["selectable"] is False
    assert "15 %" in picker["disconnected"][0]["reason"]
    assert "Cada lanzamiento pide aprobación" in picker["disconnected"][0]["agyNotice"]
    assert "90 %" in picker["disconnected"][0]["quota"][0]
    assert run_node("console.log(JSON.stringify(m.buildModelPicker(DATA)))", {"connections": []})["empty"]
    data["connections"][0]["available"] = True
    data["connections"][0]["reason"] = None
    ready = run_node("console.log(JSON.stringify(m.buildModelPicker(DATA,'antigravity_cli')))", data)
    assert ready["selectedId"] == "antigravity_cli"
    assert "Cada lanzamiento pide aprobación" in ready["executors"][0]["agyNotice"]


def test_picker_is_wired_to_read_only_connections_and_has_phone_rules():
    view = ui_text((JS / "new-session.js"))
    component = ui_text((JS / "model-picker.js"))
    css = (STATIC_DIR / "new-session.css").read_text(encoding="utf-8")
    assert 'apiGet("/gui/api/connections", token)' in view
    assert "<${ModelPicker}" in view
    assert "apiPost(" not in component
    assert "Sin conectar (" in component and '<select id="ns-model-select"' in component
    assert "picker.models.map" in component and "picker.disconnected.length" in component
    assert 'value="connect"' in component and "onConnect()" in component
    assert 'helpFor("chat.model_disconnected")' in component
    assert 'helpFor("chat.model_retry")' in component
    assert "picker.executors.map" not in component   # executor choice remains behind the ＋ menu
    assert "/* SES-T02:" in css and "@media (max-width: 599.98px)" in css
    assert "min-height: var(--target)" in re.search(r"\.ns-box-select select, \.ns-model-select select\s*\{([^}]*)\}", css).group(1)
    assert "innerHTML" not in view + component


def test_composer_accepts_agy_model_without_separate_effort():
    catalog = yaml.safe_load((ROOT / "catalog" / "models.yaml").read_text(encoding="utf-8"))
    declaration = validate_executor_config(catalog["executor_routing"])["executors"]["antigravity_cli"]
    adapter = AntigravityAdapter(notice_accepted=NOTICE_ID)
    config = {"version": 1, "executors": {"antigravity_cli": {**declaration, "enabled": True}}}
    registry = ExecutorRegistry(validate_executor_config(config), [adapter])
    service = ExecutorServices(SimpleNamespace(), registry=registry)
    service.status = lambda: {"executors": [{"executor_id": "antigravity_cli", "available": True}]}
    [option] = service._composer_options()["executors"]
    assert option["executor_id"] == "antigravity_cli" and option["available"] is True
    assert "gemini-4-argon-high" in option["models"] and option["efforts"] == []


def test_agy_is_named_in_continuity_but_still_requires_approval():
    assert continuity_api.APPS["antigravity_cli"] == ("Antigravity", "antigravity")
    assert continuity_api._app_of("antigravity_cli", "antigravity_cli") == ("Antigravity", "antigravity")
    assert "antigravity_cli" not in SUBSCRIPTION_SURFACES
    candidate = Candidate("antigravity_cli", surface="antigravity_cli", policy="no_ask",
                          within_level=True, same_folder=True)
    assert candidate.subscription is False
    assert candidate.ask_reasons() == ["paid_api"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_quota_lines_translate_window_names_and_format_reset_without_raw_iso():
    lines = run_node(
        "console.log(JSON.stringify(m.quotaLines({windows:[{group:'Copilot',window:'monthly',used_percent:40,resets_at:'2026-12-01T01:00:00Z'}]})))",
        {},
    )
    assert len(lines) == 1
    assert lines[0].startswith("Copilot · Mes: 40 % usado (queda 60 %) · reinicia el ")
    assert "monthly" not in lines[0]
    assert "2026-12-01T01:00:00Z" not in lines[0]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_copilot_with_and_without_cache_in_picker():
    without_cache = {"connections": [
        {"id": "copilot_cli", "kind": "executor", "enabled": True, "available": False,
         "session": "unknown", "verification": "unverified", "reason": "session_unverifiable"},
    ]}
    picker_no_cache = run_node("console.log(JSON.stringify(m.buildModelPicker(DATA)))", without_cache)
    assert picker_no_cache["executors"] == []
    assert picker_no_cache["disconnected"][0]["reason"] == "No se puede comprobar la sesión sin gastar cuota."

    with_cache = {"connections": [
        {"id": "copilot_cli", "kind": "executor", "enabled": True, "available": True,
         "session": "signed_in", "verification": "verified", "reason": None,
         "quota": {"status": "ok", "windows": [
             {"window": "monthly", "group": "Copilot", "used_percent": 60, "resets_at": "2026-12-01T00:00:00Z"},
         ]}},
    ]}
    picker_cached = run_node("console.log(JSON.stringify(m.buildModelPicker(DATA, 'copilot_cli')))", with_cache)
    assert picker_cached["selectedId"] == "copilot_cli"
    assert picker_cached["executors"][0]["selectable"] is True
    assert "60 % usado" in picker_cached["executors"][0]["quota"][0]
    assert "reinicia el " in picker_cached["executors"][0]["quota"][0]

    exhausted = {"connections": [
        {"id": "copilot_cli", "kind": "executor", "enabled": True, "available": False,
         "session": "signed_in", "verification": "verified", "reason": "limit_reached",
         "limit": {"code": "limit_reached", "resets_at": "2026-12-01T00:00:00Z", "target": "copilot_cli", "suggestions": []}},
    ]}
    picker_limit = run_node("console.log(JSON.stringify(m.buildModelPicker(DATA)))", exhausted)
    assert picker_limit["disconnected"][0]["selectable"] is False
    assert re.fullmatch(r"Límite alcanzado · vuelve a las \d{2}:\d{2}", picker_limit["disconnected"][0]["reason"])


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_gemini_five_states_and_agy_floor_warning_in_picker():
    for verification, label in (("unverified", "Sin comprobar"), ("verified", "Conectado")):
        eligible = {"connections": [
            {"id": "gemini", "kind": "model", "enabled": True, "available": True,
             "key_configured": True, "verification": verification},
        ]}
        out = run_node("console.log(JSON.stringify(m.buildModelPicker(DATA, 'gemini')))", eligible)
        assert out["selectedId"] == "gemini"
        assert out["models"][0]["verificationLabel"] == label
        assert out["models"][0]["quota"] == ["La API de Gemini no informa la cuota."]

    for reason, expected in (
        ("key_invalid", "Clave inválida."),
        ("no_access", "Sin acceso."),
    ):
        bad = {"connections": [{"id": "gemini", "kind": "model", "enabled": True, "available": False, "reason": reason}]}
        out = run_node("console.log(JSON.stringify(m.buildModelPicker(DATA)))", bad)
        assert out["disconnected"][0]["reason"] == expected

    no_time = {"connections": [
        {"id": "gemini", "kind": "model", "enabled": True, "available": False, "reason": "limit_reached",
         "resets_at": None, "limit": {"code": "limit_reached", "resets_at": None, "target": "gemini", "suggestions": []}},
    ]}
    out_no_time = run_node("console.log(JSON.stringify(m.buildModelPicker(DATA)))", no_time)
    assert out_no_time["disconnected"][0]["reason"] == "Límite alcanzado · sin hora conocida"

    agy_warn = {"connections": [
        {"id": "antigravity_cli", "kind": "executor", "enabled": True, "available": True, "reason": None,
         "warning": {"reason": "quota_below_launch_floor", "remaining_percent": 12, "resets_at": "2026-11-21T10:00:00Z"}},
    ]}
    out_warn = run_node("console.log(JSON.stringify(m.buildModelPicker(DATA, 'antigravity_cli')))", agy_warn)
    assert out_warn["selectedId"] == "antigravity_cli"
    assert out_warn["executors"][0]["warning"] == "88 % usado (queda 12 %); bajo el piso del 15 %"
    en_floor = run_node(f"""
      const i18n = await import({json.dumps((JS / "i18n.js").as_uri())});
      i18n.setLanguage("en");
      console.log(JSON.stringify({{
        floor: m.buildModelPicker({{connections:[{{id:"antigravity_cli",enabled:true,available:false,reason:"quota_below_launch_floor"}}]}}).disconnected[0].reason,
        warn: m.buildModelPicker({{connections:[{{id:"antigravity_cli",enabled:true,available:true,warning:{{reason:"quota_below_launch_floor",remaining_percent:12}}}}]}}).executors[0].warning,
      }}));
    """, {})
    assert en_floor["floor"] == "Over 85 % used (less than 15 % left)."
    assert en_floor["warn"] == "88 % used (12 % left); below the 15% floor"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_picker_scripts_pass_node_check_and_render_warning_and_gemini_quota():
    component = ui_text((JS / "model-picker.js"))
    assert "item.verificationLabel" in component
    assert "item.warning" in component
    assert "selected.quota.map" in component and "item.quota.map" in component
    for filename in ("model-picker-model.js", "model-picker.js"):
        checked = subprocess.run([NODE, "--check", str(JS / filename)], capture_output=True, text=True, timeout=60)
        assert checked.returncode == 0, checked.stderr


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_closed_composer_has_no_inline_warnings_or_disconnected_list_and_popover_reaches_all():
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    new_session = json.dumps((JS / "new-session.js").as_uri())
    gui_mode = json.dumps((JS / "gui-mode.js").as_uri())
    i18n_mod = json.dumps((JS / "i18n.js").as_uri())
    ext_mod = json.dumps((JS / "extensions.js").as_uri())
    script = DOM_PRELUDE + r"""
      FakeNode.prototype.contains = () => false;
      FakeNode.prototype.querySelector = () => null;
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const { setLanguage } = await import(__I18N__);
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { registerView } = await import(__EXT__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      registerView({ id: "apps", label: "Apps & agents", mode: "simple", owner: "apps", component: () => null });
      let connectionFetches = 0;
      const runWithLanguage = async (lang) => {
        setLanguage(lang);
        setCurrentMode("advanced"); // UX-T07: the Coordinator box; simple mode opens on an app
        location._hash = "#new";
        connectionFetches = 0;
        const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
        globalThis.fetch = async (path) => {
          if (path === "/gui/api/offices") return reply({ offices: [] });
          if (path === "/gui/api/bundles") return reply([{ name: "general" }]);
          if (path.startsWith("/gui/api/workflows")) return reply([]);
          if (path === "/gui/api/connections") {
            connectionFetches += 1;
            return reply({ connections: [
              { id: "gemini", enabled: false, available: false, missing_step: "key" },
              { id: "ollama", enabled: false, available: false, reason: "unreachable" },
            ] });
          }
          if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
          if (path.startsWith("/gui/api/runs")) return reply([]);
          throw new Error("Unexpected fake API request: " + path);
        };
        const root = document.createElement("div");
        render(html`<${NewSession} token="fake" mock=${true} />`, root);
        await waitUntil(() => Boolean(allElements(root).find((node) => hasClass(node, "ns-no-model-chip"))),
          5000, "no model chip in " + lang);
        const composer = allElements(root).find((node) => hasClass(node, "ns-composer"));
        const closedNodes = allElements(composer);
        const closedNotices = closedNodes.filter((node) => hasClass(node, "ns-picker-notice")).length;
        const closedNotes = closedNodes.filter((node) => hasClass(node, "ns-no-model-note")).length;
        const closedDisconnected = closedNodes.filter((node) => hasClass(node, "ns-picker-disconnected")).length;
        const chip = closedNodes.find((node) => hasClass(node, "ns-no-model-chip"));
        const chipText = chip.textContent.trim();
        const chipTag = chip.localName;
        const barControls = allElements(allElements(composer).find((node) => hasClass(node, "ns-box-controls")))
          .filter((node) => !node.hidden && ["button", "select", "a"].includes(node.localName)
            && !hasClass(node, "help-toggle") && !hasClass(node.parentNode, "ns-plus-menu"))
          .length;
        chip.emit("click", { target: chip });
        await waitUntil(() => Boolean(allElements(composer).find((node) => node.id === "ns-auto-popover")),
          5000, "popover opened in " + lang);
        const popover = allElements(composer).find((node) => node.id === "ns-auto-popover");
        const popoverText = popover.textContent;
        const retryBtn = allElements(popover).find((node) => node.localName === "button"
          && /Retry|Reintentar/.test(node.textContent));
        const beforeRetry = connectionFetches;
        retryBtn.emit("click", { target: retryBtn });
        await waitUntil(() => connectionFetches > beforeRetry, 5000, "retry connections");
        const appsLink = allElements(popover).find((node) => node.localName === "a" && node.getAttribute("href") === "#apps");
        render(null, root);
        return {
          closedNotices, closedNotes, closedDisconnected, chipText, chipTag, barControls,
          popoverText, hasRetry: Boolean(retryBtn), hasAppsLink: Boolean(appsLink),
        };
      };
      const es = await runWithLanguage("es");
      const en = await runWithLanguage("en");
      console.log(JSON.stringify({ es, en }));
    """.replace("__PREACT__", preact).replace("__NEW_SESSION__", new_session) \
        .replace("__GUI_MODE__", gui_mode).replace("__I18N__", i18n_mod).replace("__EXT__", ext_mod)
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", timeout=60)
    assert completed.returncode == 0, completed.stderr
    out = json.loads(completed.stdout)
    for lang, expected_chip, expected_disconn, expected_local in (
        ("es", "Sin modelo | Conectar", "Sin conectar (2)", "Tu mensaje se queda escrito. No sale de este equipo."),
        ("en", "No model | Connect", "Not connected (2)", "Your message stays written. Nothing leaves this PC."),
    ):
        res = out[lang]
        assert res["closedNotices"] == 0 and res["closedNotes"] == 0 and res["closedDisconnected"] == 0
        assert res["chipTag"] == "button" and res["chipText"] == expected_chip
        assert res["barControls"] <= 6
        assert expected_disconn in res["popoverText"]
        assert expected_local in res["popoverText"]
        assert res["hasRetry"] is True and res["hasAppsLink"] is True
    css = (STATIC_DIR / "new-session.css").read_text(encoding="utf-8")
    chip_css = re.search(r"\.ns-no-model-chip\s*\{([^}]*)\}", css).group(1)
    assert "--warn" not in chip_css


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_no_model_chip_also_shows_when_only_an_app_is_connected():
    # GUI5-T03: a connected app (executor) with no model connected is still the «no model» state; the app stays
    # reachable in the chip's popover.
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    script = DOM_PRELUDE + r"""
      FakeNode.prototype.contains = () => false;
      FakeNode.prototype.querySelector = () => null;
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      setCurrentMode("advanced"); // UX-T07: the Coordinator box; simple mode opens on an app
      location._hash = "#new";
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      globalThis.fetch = async (path) => {
        if (path === "/gui/api/offices") return reply({ offices: [] });
        if (path === "/gui/api/bundles") return reply([{ name: "general" }]);
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path === "/gui/api/connections") return reply({ connections: [
          { id: "codex_cli", enabled: true, available: true },
          { id: "ollama", enabled: false, available: false, reason: "unreachable" },
        ] });
        if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
        if (path.startsWith("/gui/api/runs")) return reply([]);
        throw new Error("Unexpected fake API request: " + path);
      };
      const root = document.createElement("div");
      render(html`<${NewSession} token="fake" mock=${true} />`, root);
      await waitUntil(() => Boolean(allElements(root).find((node) => hasClass(node, "ns-no-model-chip"))), 5000, "no model chip");
      const composer = allElements(root).find((node) => hasClass(node, "ns-composer"));
      const chip = allElements(composer).find((node) => hasClass(node, "ns-no-model-chip"));
      const chipText = chip.textContent.trim();
      chip.emit("click", { target: chip });
      await waitUntil(() => Boolean(allElements(composer).find((node) => node.id === "ns-auto-popover")), 5000, "popover");
      const popover = allElements(composer).find((node) => node.id === "ns-auto-popover");
      const app = allElements(popover).find((node) => node.localName === "button" && hasClass(node, "ns-auto-option")
        && node.textContent.includes("Codex"));
      console.log(JSON.stringify({ chipText, app: Boolean(app), appDisabled: Boolean(app?.disabled),
        popoverText: popover.textContent }));
      render(null, root);
    """.replace("__PREACT__", preact).replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri())) \
        .replace("__GUI_MODE__", json.dumps((JS / "gui-mode.js").as_uri()))
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", timeout=60)
    assert completed.returncode == 0, completed.stderr
    out = json.loads(completed.stdout)
    assert out["chipText"] == "Sin modelo | Conectar"
    assert out["app"] is True and out["appDisabled"] is False
    assert "Sin conectar (1)" in out["popoverText"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_failed_connection_check_says_so_on_the_chip_and_keeps_the_alert_one_click_away():
    # GUI5-T03: when reading the connections fails, the closed chip must not claim «no model»; the alert and Retry
    # live in the chip's popover.
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    script = DOM_PRELUDE + r"""
      FakeNode.prototype.contains = () => false;
      FakeNode.prototype.querySelector = () => null;
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const { setLanguage } = await import(__I18N__);
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      const runWithLanguage = async (lang) => {
        setLanguage(lang);
        setCurrentMode("advanced"); // UX-T07: the Coordinator box; simple mode opens on an app
        location._hash = "#new";
        const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
        globalThis.fetch = async (path) => {
          if (path === "/gui/api/offices") return reply({ offices: [] });
          if (path === "/gui/api/bundles") return reply([{ name: "general" }]);
          if (path.startsWith("/gui/api/workflows")) return reply([]);
          if (path === "/gui/api/connections") return { ok: false, status: 500, json: async () => ({ detail: "down" }) };
          if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
          if (path.startsWith("/gui/api/runs")) return reply([]);
          throw new Error("Unexpected fake API request: " + path);
        };
        const root = document.createElement("div");
        render(html`<${NewSession} token="fake" mock=${true} />`, root);
        await waitUntil(() => Boolean(allElements(root).find((node) => hasClass(node, "ns-auto-trigger")
          && /checked|comprobar/.test(node.textContent))), 5000, "failed check chip in " + lang);
        const composer = allElements(root).find((node) => hasClass(node, "ns-composer"));
        const chip = allElements(composer).find((node) => hasClass(node, "ns-auto-trigger"));
        const chipText = chip.textContent.trim();
        const closedAlerts = allElements(composer).filter((node) => node.getAttribute && node.getAttribute("role") === "alert").length;
        chip.emit("click", { target: chip });
        await waitUntil(() => Boolean(allElements(composer).find((node) => node.id === "ns-auto-popover")), 5000, "popover");
        const popover = allElements(composer).find((node) => node.id === "ns-auto-popover");
        const alert = allElements(popover).find((node) => node.getAttribute && node.getAttribute("role") === "alert");
        const retry = allElements(popover).find((node) => node.localName === "button" && /Retry|Reintentar/.test(node.textContent));
        render(null, root);
        return { chipText, closedAlerts, alert: Boolean(alert), retry: Boolean(retry) };
      };
      const es = await runWithLanguage("es");
      const en = await runWithLanguage("en");
      console.log(JSON.stringify({ es, en }));
    """.replace("__PREACT__", preact).replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri())) \
        .replace("__GUI_MODE__", json.dumps((JS / "gui-mode.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri()))
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", timeout=60)
    assert completed.returncode == 0, completed.stderr
    out = json.loads(completed.stdout)
    assert out["es"]["chipText"] == "Modelos sin comprobar"
    assert out["en"]["chipText"] == "Models not checked"
    for lang in ("es", "en"):
        assert out[lang]["closedAlerts"] == 0
        assert out[lang]["alert"] is True and out[lang]["retry"] is True


def test_codex_and_copilot_offer_the_usual_efforts_in_the_composer():
    """EXA-T18: the composer lists low, medium and high for both apps, not only the one value seen in old tests."""
    from multiagent.executors.codex import CodexExecutorAdapter
    from multiagent.executors.copilot import CopilotAdapter

    catalog = yaml.safe_load((ROOT / "catalog" / "models.yaml").read_text(encoding="utf-8"))
    declared = validate_executor_config(catalog["executor_routing"])["executors"]
    config = {"version": 1, "executors": {name: {**declared[name], "enabled": True}
                                          for name in ("codex_cli", "copilot_cli")}}
    registry = ExecutorRegistry(validate_executor_config(config), [CodexExecutorAdapter(), CopilotAdapter()])
    service = ExecutorServices(SimpleNamespace(), registry=registry)
    service.status = lambda: {"executors": [{"executor_id": "codex_cli", "available": True},
                                            {"executor_id": "copilot_cli", "available": True}]}
    options = {row["executor_id"]: row for row in service._composer_options()["executors"]}
    assert {"low", "medium", "high"} <= set(options["codex_cli"]["efforts"])
    assert {"low", "medium", "high"} <= set(options["copilot_cli"]["efforts"])
    assert "ultra" in options["codex_cli"]["efforts"]


def test_the_composer_options_say_which_levels_are_unverified():
    """EXA-T20b: ``effort_states`` marks each level (vendor documents: unverified) and ``effort_refused`` starts empty."""
    from multiagent.executors.codex import CodexExecutorAdapter
    from multiagent.executors.copilot import CopilotAdapter
    from multiagent.gui.composer_options_api import composer_options

    catalog = yaml.safe_load((ROOT / "catalog" / "models.yaml").read_text(encoding="utf-8"))
    declared = validate_executor_config(catalog["executor_routing"])["executors"]
    config = {"version": 1, "executors": {name: {**declared[name], "enabled": True}
                                          for name in ("codex_cli", "copilot_cli")}}
    registry = ExecutorRegistry(validate_executor_config(config), [CodexExecutorAdapter(), CopilotAdapter()])
    service = ExecutorServices(SimpleNamespace(), registry=registry)
    service.status = lambda: {"executors": [{"executor_id": "codex_cli", "available": True},
                                            {"executor_id": "copilot_cli", "available": True}]}
    options = {row["executor_id"]: row for row in service._composer_options()["executors"]}
    for name in ("codex_cli", "copilot_cli"):
        assert set(options[name]["effort_states"]) == set(options[name]["efforts"])
        assert set(options[name]["effort_states"].values()) == {"unverified"}
        assert options[name]["effort_refused"] == {}

    class Connections:
        def fresh_snapshot(self):
            return {"connections": [{"id": "codex_cli", "kind": "executor", "enabled": True, "available": True}]}

    joined = composer_options(SimpleNamespace(executors=service), connections=Connections())["options"]
    (codex,) = joined
    assert codex["efforts"] == options["codex_cli"]["efforts"]
    assert codex["effort_states"] == options["codex_cli"]["effort_states"] and codex["effort_refused"] == {}



def test_levels_read_from_the_help_do_not_change_the_composer_options(tmp_path):
    """EXA-T20a: the record of the help is kept, but the composer options stay as before (EXA-T20b changes them)."""
    from fastapi.testclient import TestClient

    from multiagent.adapters.fake import FakeAdapter
    from multiagent.api import create_app
    from multiagent.config import Settings
    from multiagent.gui.token import ensure_token
    from multiagent.services import ApplicationServices

    def detector(**kwargs):
        apps = [{"app": app, "detection": "detected", "executable_found": True, "version": "1.2.3",
                 "session": {"state": "signed_in"}} for app in ("claude", "codex", "copilot", "agy")]
        if kwargs.get("read_effort_help"):
            for row in apps:
                if row["app"] == "copilot":
                    row.update(effort_levels=["none", "minimal", "low", "medium", "high", "xhigh", "max"],
                               help_result="listed_in_help")
                elif row["app"] == "codex":
                    row.update(effort_levels=["minimal", "low"], help_result="listed_in_help")
        return {"contexts": {"packaged_process": {"state": "measured", "apps": apps}}}

    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False, gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings, dry_run=True, adapter_overrides={"ollama": FakeAdapter()})
    try:
        services.connections.detector = detector
        services.connections.require_discovery_consent = True
        services.usage.plans = lambda: {"apps": []}
        services.gui_settings.set_app_discovery("accepted")
        token = ensure_token(settings.gui_token_file)
        with TestClient(create_app(services=services), base_url="http://localhost") as client:
            headers = {"Authorization": f"Bearer {token}"}

            def options():
                body = client.get("/gui/api/composer/options", headers=headers).json()
                return [{key: value for key, value in option.items() if key != "checked_at"} for option in body["options"]]

            before = options()
            services.connections.set_help_read("accepted")
            with services.tasks.store.db.connect() as conn:
                recorded = conn.execute("SELECT COUNT(*) FROM team_events WHERE type='executor.effort_levels_read'").fetchone()[0]
            assert recorded == 2
            after = options()
        assert after == before
        efforts = {option["id"]: option["efforts"] for option in after}
        assert "xhigh" not in efforts["copilot_cli"] and "minimal" not in efforts["copilot_cli"]
    finally:
        services.runs.close()
