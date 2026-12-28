# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T32: agy without notice loop, console-close always rechecks, retry clears failed live cache, plain EN/ES texts."""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import usage as usage_module
from multiagent.services.errors import ServiceError
from multiagent.sessions import live_quota
from multiagent.setup import guided
from session_fixtures import make_services, make_stores
from tests.test_gui9_launch import DOM_PRELUDE

APPS = STATIC_DIR / "extensions" / "apps"
JS = STATIC_DIR / "js"
VENDOR = STATIC_DIR / "vendor" / "htm-preact-standalone.module.js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

AGY_USAGE_TEXT = (
    "Gemini Models\tWeekly Limit Remaining\t90%\t2026-11-25T10:00:00Z\n"
    "Gemini Models\tFive Hour Limit Remaining\t75%\t2026-11-20T15:00:00Z\n"
)


def _node(script: str, language: str = "en-US"):
    nav = ["--import", f"data:text/javascript,Object.defineProperty(globalThis,'navigator',{{value:{{language:{json.dumps(language)}}},configurable:true}})"]
    run = subprocess.run([NODE, *nav, "--input-type=module", "-e", script], capture_output=True, text=True,
                         encoding="utf-8", cwd=STATIC_DIR, env={**os.environ, "TZ": "UTC"}, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def _apps_dom_prelude() -> str:
    return DOM_PRELUDE + f"""
Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "en-US" }}, configurable: true }});
globalThis.setInterval = () => 0;
const {{ setCurrentMode }} = await import({json.dumps((JS / 'gui-mode.js').as_uri())});
const {{ setLanguage }} = await import({json.dumps((JS / 'i18n.js').as_uri())});
const {{ AppsView }} = await import({json.dumps((APPS / 'index.js').as_uri())});
const {{ render, html }} = await import({json.dumps(VENDOR.as_uri())});
"""


@needs_node
@pytest.mark.parametrize("lang,activate_state", [
    ("en", "Activation needed"),
    ("es", "Falta activar"),
])
def test_agy_ready_and_paused_use_activate_and_resume_never_notice_loop(lang, activate_state):
    out = _node(f"""
      const {{ setLanguage }} = await import({json.dumps((JS / "i18n.js").as_uri())});
      setLanguage({json.dumps(lang)});
      const m = await import({json.dumps((APPS / "model.js").as_uri())});
      const row = {{
        id: "antigravity_cli", kind: "executor", installed: true, session: "signed_in",
        enabled: false, notice_accepted: false, available: false, reason: "notice_not_accepted", missing_step: "enable",
      }};
      const plans = {{ antigravity_cli: {{ notice: {{ command: ["agy"], source: "https://antigravity.google/docs/cli/install", source_date: "2026-12-12" }} }} }};
      const build = (mode, act) => m.buildAppsView({{ connections: [row] }}, {{ allow_launch: true, console_supported: true, plans }}, mode, act ? {{ executors: [act] }} : null, true).executors[0];
      const readySimple = build("simple", {{ id: "antigravity_cli", state: "ready" }});
      const readyAdv = build("advanced", {{ id: "antigravity_cli", state: "ready" }});
      const pausedSimple = build("simple", {{ id: "antigravity_cli", state: "paused", paused: {{ reason: "stopped_by_person", changes: [] }} }});
      const pausedAdv = build("advanced", {{ id: "antigravity_cli", state: "paused", paused: {{ reason: "stopped_by_person", changes: [] }} }});
      const unreadable = build("simple", null);
      const outcomeReady = m.consoleOutcome("install", {{ state: "closed", console_exit_code: 0 }}, row, "Antigravity (agy)", {{ id: "antigravity_cli", state: "ready" }});
      const outcomeNullFailed = m.consoleOutcome("install", {{ state: "closed", console_exit_code: 0 }}, null, "Antigravity (agy)", {{ id: "antigravity_cli", state: "ready" }});
      const outcomeNoticeFallback = m.consoleOutcome("notice", {{ state: "closed", console_exit_code: 0 }}, row, "Antigravity (agy)", null);
      console.log(JSON.stringify({{
        readySimple: {{ simpleState: readySimple.simpleState, simpleStep: readySimple.simpleStep, kind: readySimple.action?.kind, primary: readySimple.primary }},
        readyAdv: {{ simpleState: readyAdv.simpleState, simpleStep: readyAdv.simpleStep, kind: readyAdv.action?.kind, primary: readyAdv.primary }},
        pausedSimple: {{ simpleState: pausedSimple.simpleState, simpleStep: pausedSimple.simpleStep, kind: pausedSimple.action?.kind, primary: pausedSimple.primary }},
        pausedAdv: {{ simpleState: pausedAdv.simpleState, simpleStep: pausedAdv.simpleStep, kind: pausedAdv.action?.kind, primary: pausedAdv.primary }},
        unreadable: {{ simpleState: unreadable.simpleState, simpleStep: unreadable.simpleStep, kind: unreadable.action?.kind, step: unreadable.action?.step, primary: unreadable.primary }},
        outcomeReady,
        outcomeNullFailed,
        outcomeNoticeFallback,
      }}));
    """, language=lang)

    for entry in (out["readySimple"], out["readyAdv"]):
        assert entry["simpleState"] == activate_state
        assert entry["simpleStep"] == "activate"
        assert entry["kind"] == "enable_executor"
        assert entry["primary"] == "activate"

    for entry in (out["pausedSimple"], out["pausedAdv"]):
        assert entry["simpleStep"] == "resume"
        assert entry["kind"] == "enable_executor"
        assert entry["primary"] == "activate"

    assert out["unreadable"]["simpleStep"] == "notice"
    assert out["unreadable"]["kind"] == "console" and out["unreadable"]["step"] == "notice"
    assert out["unreadable"]["primary"] == "console"

    assert out["outcomeReady"]["tone"] == "notice"
    assert out["outcomeNullFailed"]["tone"] == "error"
    if lang == "es":
        assert "está instalada y falta activarla. Pulsa «Activar»" in out["outcomeReady"]["text"]
        assert "aviso inicial" not in out["outcomeReady"]["text"]
        assert "aviso inicial" in out["outcomeNoticeFallback"]["text"]
    else:
        assert "installed and ready to activate. Click “Activate”" in out["outcomeReady"]["text"]
        assert "first-run notice" not in out["outcomeReady"]["text"]
        assert "first-run notice" in out["outcomeNoticeFallback"]["text"]


@needs_node
@pytest.mark.parametrize("lang,activate_label,resume_label", [
    ("en", "Activate", "Resume"),
    ("es", "Activar", "Reanudar"),
])
def test_agy_card_renders_primary_activate_or_resume_button_and_other_three_apps_keep_steps(lang, activate_label, resume_label):
    out = _node(_apps_dom_prelude() + f"""
      const now = new Date().toISOString();
      const baseConnections = [
        {{ id: "claude_cli", kind: "executor", measured: true, installed: false, available: false, reason: "not_installed", missing_step: "install", checked_at: now }},
        {{ id: "codex_cli", kind: "executor", measured: true, installed: true, session: "signed_out", available: false, reason: "session_missing", missing_step: "session", checked_at: now }},
        {{ id: "copilot_cli", kind: "executor", measured: true, installed: true, session: "unknown", enabled: false, available: false, reason: "session_unverifiable", checked_at: now }},
        {{ id: "antigravity_cli", kind: "executor", measured: true, installed: true, session: "signed_in", enabled: false, notice_accepted: false, available: false, reason: "notice_not_accepted", missing_step: "enable", checked_at: now }},
      ];
      let activations = [
        {{ id: "claude_cli", state: "not_installed" }},
        {{ id: "codex_cli", state: "no_session" }},
        {{ id: "copilot_cli", state: "ready" }},
        {{ id: "antigravity_cli", state: "ready" }},
      ];
      const plans = Object.fromEntries(["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"].map((id) => [
        id, {{ install: {{ command: [id, "install"], source: "https://example.test", source_date: "2026-12-12" }},
               login: {{ command: [id, "login"], source: "https://example.test", source_date: "2026-12-12" }},
               notice: {{ command: ["agy"], source: "https://example.test", source_date: "2026-12-12" }} }}
      ]));
      globalThis.fetch = async (path) => {{
        const url = String(path);
        const payload = url.includes("/connections?cached=1") ? {{ connections: baseConnections }}
          : url.includes("/executors/activations") ? {{ executors: activations }}
          : url.includes("/setup/status") ? {{ allow_launch: true, console_supported: true, plans }}
          : url.includes("/connections/discovery") ? {{ answer: "accepted" }}
          : {{ options: [] }};
        return {{ ok: true, status: 200, json: async () => payload }};
      }};
      const root = document.createElement("div");
      const paint = async () => {{
        render(null, root);
        setCurrentMode("simple");
        setLanguage({json.dumps(lang)});
        render(html`<${{AppsView}} token="fake" />`, root);
        await waitUntil(() => allElements(root).filter((n) => hasClass(n, "apps-card")).length === 4
          && !allElements(root).some((n) => hasClass(n, "wait")), 5000, "cards ready");
        await new Promise((r) => setTimeout(r, 80));
        const map = {{}};
        for (const card of allElements(root).filter((n) => hasClass(n, "apps-card"))) {{
          const name = allElements(card).find((n) => hasClass(n, "apps-card-name"))?.textContent;
          const primary = allElements(card).filter((n) => n.localName === "button" && hasClass(n, "btn") && !hasClass(n, "secondary"))
            .map((n) => n.textContent.trim());
          const allButtons = allElements(card).filter((n) => n.localName === "button").map((n) => n.textContent.trim());
          map[name] = {{ primary, allButtons, text: card.textContent }};
        }}
        return map;
      }};
      const readyMap = await paint();
      activations = activations.map((a) => a.id === "antigravity_cli"
        ? {{ id: "antigravity_cli", state: "paused", paused: {{ reason: "stopped_by_person", changes: [] }} }}
        : a);
      const pausedMap = await paint();
      console.log(JSON.stringify({{ readyMap, pausedMap }}));
      render(null, root);
    """, language=lang)

    do_it = "Hazlo por mí" if lang == "es" else "Do it for me"
    ready_agy = out["readyMap"]["Antigravity (agy)"]
    assert ready_agy["primary"] == [activate_label]
    assert do_it not in ready_agy["allButtons"]

    paused_agy = out["pausedMap"]["Antigravity (agy)"]
    assert paused_agy["primary"] == [resume_label]
    assert do_it not in paused_agy["allButtons"]

    assert out["readyMap"]["Claude Code"]["primary"] == [do_it]
    assert out["readyMap"]["Codex CLI"]["primary"] == [do_it]
    assert out["readyMap"]["GitHub Copilot CLI"]["primary"] == [activate_label]


@needs_node
def test_closing_console_always_rechecks_even_when_another_check_is_running():
    out = _node(_apps_dom_prelude() + """
      const now = new Date().toISOString();
      const pending = [];
      let checkCount = 0;
      let consolePolls = 0;
      const agyMissing = { id: "antigravity_cli", kind: "executor", measured: true, installed: false, available: false, reason: "not_installed", missing_step: "install", checked_at: now };
      const agyInstalled = { id: "antigravity_cli", kind: "executor", measured: true, installed: true, session: "signed_in", enabled: false, notice_accepted: false, available: false, reason: "notice_not_accepted", missing_step: "enable", checked_at: now };
      let currentRow = agyMissing;

      globalThis.fetch = (path, options = {}) => {
        const url = String(path);
        const reply = (payload) => Promise.resolve({ ok: true, status: 200, json: async () => payload });
        if (url.includes("/connections?cached=1")) return reply({ connections: [currentRow] });
        if (url.includes("/executors/activations")) return reply({ executors: [{ id: "antigravity_cli", state: currentRow === agyInstalled ? "ready" : "not_installed" }] });
        if (url.includes("/setup/status")) return reply({ allow_launch: true, console_supported: true, plans: { antigravity_cli: { install: { command: ["agy-install"], source: "https://example.test", source_date: "2026-12-12" } } } });
        if (url.includes("/connections/discovery")) return reply({ answer: "accepted" });
        if (url.includes("/setup/console") && options.method === "POST") {
          return reply({ console_id: "c-agy", state: "open", plan: { command: ["agy-install"] } });
        }
        if (url.includes("/setup/console")) {
          consolePolls += 1;
          return reply({ console_id: "c-agy", state: "closed", console_exit_code: 0 });
        }
        if (url.includes("/connections/antigravity_cli/check?retry=1")) {
          checkCount += 1;
          const seq = checkCount;
          return new Promise((resolve) => pending.push({ seq, resolve: (payload) => resolve({ ok: true, status: 200, json: async () => payload }) }));
        }
        return reply({ options: [] });
      };
      const scheduled = [];
      globalThis.setInterval = (fn, delay) => { if (delay === 4000) scheduled.push(fn); return scheduled.length; };
      globalThis.clearInterval = () => {};

      const root = document.createElement("div");
      setCurrentMode("simple");
      setLanguage("es");
      render(html`<${AppsView} token="fake" />`, root);
      await waitUntil(() => allElements(root).some((n) => n.localName === "button" && n.textContent.trim() === "Volver a comprobar"), 5000, "recheck btn");

      // Start an earlier check BEFORE the console closes.
      const recheckBtn = allElements(root).find((n) => n.localName === "button" && n.textContent.trim() === "Volver a comprobar");
      recheckBtn.emit("click");
      await waitUntil(() => checkCount === 1 && recheckBtn.disabled === true, 5000, "first check in flight");

      // Open console and confirm while Check 1 is still in flight.
      const doItBtn = allElements(root).find((n) => n.localName === "button" && n.textContent.trim() === "Hazlo por mí");
      doItBtn.emit("click");
      await waitUntil(() => allElements(root).some((n) => n.localName === "button" && n.textContent.trim() === "Sí, hazlo"), 5000, "confirm");
      allElements(root).find((n) => n.localName === "button" && n.textContent.trim() === "Sí, hazlo").emit("click");
      await waitUntil(() => scheduled.length >= 1, 5000, "polling started");

      // User finishes installing agy and closes console; console poll returns closed -> MUST send Check 2 even though Check 1 is still open!
      currentRow = agyInstalled;
      scheduled[scheduled.length - 1]();
      await waitUntil(() => consolePolls >= 1 && checkCount === 2, 5000, "second check sent on close");

      // Check 1 (started before close) finishes stale with agyMissing; Check 2 stays pending, and card MUST NOT fail or overwrite with Check 1!
      pending[0].resolve(agyMissing);
      await new Promise((r) => setTimeout(r, 80));
      const agyCard = () => allElements(root).find((n) => hasClass(n, "apps-card"));
      const midOutcomeErrors = allElements(agyCard()).filter((n) => hasClass(n, "error")).map((n) => n.textContent);
      const midDisabled = allElements(agyCard()).find((n) => n.localName === "button" && /Comprobando|Volver a comprobar/.test(n.textContent))?.disabled;

      // Check 2 finishes with agyInstalled -> shows notice outcome to Activate, NEVER red failure!
      pending[1].resolve(agyInstalled);
      await waitUntil(() => allElements(agyCard()).some((n) => /está instalada y falta activarla/.test(n.textContent)), 5000, "outcome visible");
      const errorsAfter = allElements(agyCard()).filter((n) => hasClass(n, "error")).map((n) => n.textContent);
      const primaryAfter = allElements(agyCard()).filter((n) => n.localName === "button" && hasClass(n, "btn") && !hasClass(n, "secondary")).map((n) => n.textContent.trim());
      console.log(JSON.stringify({ checkCount, midOutcomeErrors, midDisabled, errorsAfter, primaryAfter, text: agyCard().textContent }));
      render(null, root);
    """, language="es-ES")

    assert out["checkCount"] == 2
    assert out["midOutcomeErrors"] == []
    assert out["midDisabled"] is True
    assert out["errorsAfter"] == []
    assert out["primaryAfter"] == ["Activar"]
    assert "está instalada y falta activarla. Pulsa «Activar»" in out["text"]
    assert "no se pudo comprobar" not in out["text"]


def test_retry_forgets_only_failed_live_readings_for_copilot_and_agy(tmp_path, monkeypatch):
    now = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    reset = datetime(2026, 12, 1, tzinfo=timezone.utc)
    stores = make_stores(tmp_path)
    services = make_services(stores, apps_signals_real=True, usage_copilot_cache_file=tmp_path / "no-cache.json")
    try:
        services.usage.clock = lambda: now
        services.connections.clock = lambda: now
        services.connections.detector = lambda **kw: {"contexts": {"packaged_process": {"apps": [
            {"app": app, "detection": "detected", "version": "1.2.3",
             "session": {"state": "unknown" if app in {"copilot", "agy"} else "signed_in"}}
            for app in ("claude", "codex", "copilot", "agy")]}}}
        monkeypatch.setattr(usage_module.shutil, "which", lambda name: f"C:/bin/{name}.exe" if name in {"copilot", "agy"} else None)
        monkeypatch.setattr(usage_module.time, "monotonic", lambda: 100.0)  # frozen clock (< 60 s cache window)

        copilot_replies = iter([
            (None, "source_unavailable: copilot live quota failed"),
            (live_quota.CopilotQuota(now, reset, 100, 60, 60, False, False, now), None),
        ])
        copilot_calls = []

        def copilot_runner(exe, at):
            copilot_calls.append(exe)
            return next(copilot_replies)

        agy_replies = iter([
            (0, "Error: not signed in"),
            (0, AGY_USAGE_TEXT),
        ])
        agy_calls = []

        def agy_runner(argv, timeout):
            agy_calls.append(list(argv))
            return next(agy_replies)

        services.usage.copilot_runner = copilot_runner
        services.usage.agy_runner = agy_runner

        # 1) Initial check fails for Copilot and agy; non-retry reuses cached failures.
        c_fail = services.connections.check("copilot_cli")
        assert c_fail["session"] == "unknown"
        assert len(copilot_calls) == 1
        assert services.connections.check("copilot_cli")["session"] == "unknown"
        assert len(copilot_calls) == 1

        a_fail = services.connections.check("antigravity_cli")
        assert a_fail["session"] == "unknown"
        assert len(agy_calls) == 1
        assert services.connections.check("antigravity_cli")["session"] == "unknown"
        assert len(agy_calls) == 1

        # Retrying another app never drops Copilot/agy caches.
        services.connections.check("claude_cli", retry=True)
        assert len(copilot_calls) == 1 and len(agy_calls) == 1

        # 2) User signs in -> retry=True (and ?retry=1) immediately re-reads without waiting 60s.
        token = ensure_token(services.settings.gui_token_file)
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        with TestClient(create_app(services=services), base_url="http://localhost") as client:
            c_ok = client.post("/gui/api/connections/copilot_cli/check?retry=1", headers=headers, json={}).json()
            assert c_ok["session"] == "signed_in" and c_ok["verification"] == "verified"
            assert c_ok["reason"] == "disabled" and len(copilot_calls) == 2

            # Good Copilot reading is reused on subsequent retry within 60s.
            c_cached = client.post("/gui/api/connections/copilot_cli/check?retry=1", headers=headers, json={}).json()
            assert c_cached["session"] == "signed_in" and len(copilot_calls) == 2

            a_ok = client.post("/gui/api/connections/antigravity_cli/check?retry=1", headers=headers, json={}).json()
            assert a_ok["session"] == "signed_in" and a_ok["quota"]["status"] == "ok" and len(agy_calls) == 2

            # Good agy reading is reused on subsequent retry within 60s.
            a_cached = client.post("/gui/api/connections/antigravity_cli/check?retry=1", headers=headers, json={}).json()
            assert a_cached["session"] == "signed_in" and len(agy_calls) == 2
    finally:
        services.runs.close()


def test_person_activation_still_required_with_approval(tmp_path):
    stores = make_stores(tmp_path)
    services = make_services(stores)
    try:
        services.connections.detector = lambda **kw: {"contexts": {"packaged_process": {"apps": [
            {"app": app, "detection": "detected", "path": f"C:\\synthetic\\{app}.exe", "version": "1.2.3",
             "session": {"state": "unknown" if app == "agy" else "signed_in"}}
            for app in ("claude", "codex", "copilot", "agy")]}}}
        services.usage.plans = lambda: {"apps": [{"app": "antigravity", "status": "ok", "windows": [
            {"window": "weekly", "group": "Gemini", "used_percent": 10, "resets_at": "2026-12-01T00:00:00Z"}]}]}

        row = services.connections.check("antigravity_cli", retry=True)
        assert row["enabled"] is False and row["available"] is False
        assert services.executor_activations.active_ids() == []
        with pytest.raises(ServiceError):
            services.executor_activations.activate("antigravity_cli", "missing-approval")
        asked = services.executor_activations.request("antigravity_cli")
        services.user_approvals.decide(asked["approval_id"], "approve")
        services.executor_activations.activate("antigravity_cli", asked["approval_id"])
        assert services.executor_activations.active_ids() == ["antigravity_cli"]
    finally:
        services.runs.close()


@needs_node
def test_i18n_texts_in_en_and_es():
    dicts = _node(f"""
      import apps from {json.dumps((APPS / "i18n.js").as_uri())};
      console.log(JSON.stringify({{ en: apps.en, es: apps.es }}));
    """)

    for lang in ("en", "es"):
        d = dicts[lang]
        for key in (
            "ext.apps.reason.session_unverifiable",
            "ext.apps.reason_simple.session_unverifiable",
            "ext.apps.login.unverified.detail",
            "ext.apps.console.outcome.session_unverifiable",
        ):
            val = d[key].lower()
            assert "quota" not in val and "cuota" not in val and "cupo" not in val, (lang, key, d[key])
            assert "from a chat" not in val and "desde un chat" not in val, (lang, key, d[key])
            assert "activate" not in val and "activar" not in val, (lang, key, d[key])

        assert "adapter" not in d["ext.apps.console.outcome.probe"].lower()
        assert "adaptador" not in d["ext.apps.console.outcome.probe"].lower()

    assert dicts["es"]["ext.apps.console.outcome.session_unverifiable"] == (
        "No se pudo confirmar la sesión de {name}. Si ya iniciaste sesión, pulsa «Volver a comprobar» dentro de un momento."
    )
    assert dicts["es"]["ext.apps.console.outcome.install"] == (
        "{name} todavía no está instalada. Pulsa «Hazlo por mí» o «Guíame» para terminar de instalarla y después «Volver a comprobar»."
    )
    assert "comprobar" in dicts["es"]["ext.apps.console.outcome.probe"].lower() and "«Comprobar»" in dicts["es"]["ext.apps.console.outcome.probe"]
    assert "check" in dicts["en"]["ext.apps.console.outcome.probe"].lower() and "“Check”" in dicts["en"]["ext.apps.console.outcome.probe"]
    assert dicts["en"]["ext.apps.reason_simple.session_unverifiable"] != dicts["en"]["ext.apps.reason.session_unverifiable"]


def test_guided_texts_have_no_path_or_prerequisite_in_en_and_es():
    for lang, npm_sub, tool_sub in (
        ("en", "Node.js", "A program needed for this step is missing: codex"),
        ("es", "Falta Node.js. Instálalo desde su página oficial y pulsa otra vez «Hazlo por mí».",
               "Falta un programa que este paso necesita: codex. Instálalo, cierra esta ventana y pulsa otra vez «Hazlo por mí»."),
    ):
        for app, step, expected in (("codex", "install", npm_sub), ("codex", "login", tool_sub)):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = guided.console_step(app, step, wait=lambda _: None, run=lambda *a, **kw: pytest.fail("must not run"),
                                           find=lambda _: None, language=lang)
            assert code == 1
            text = buf.getvalue()
            assert "PATH" not in text and "prerequisite" not in text.lower() and "requisito previo" not in text.lower()
            assert expected in text
