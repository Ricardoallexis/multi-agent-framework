# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T54a: guided install, sign-in, notice, starter catalog, and local time on Apps."""
from __future__ import annotations

import functools
import http.server
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from edge_gate import EDGE, EDGE_CLOSE_JS, EdgeServer, needs_edge
from multiagent.gui import STATIC_DIR
from multiagent.gui.security import require_json, require_token
from multiagent.gui.setup_api import APP_STEPS, HELP_LINKS, TOOL_TO_APP, add_setup_routes
from multiagent.services.errors import ServiceError
from multiagent.setup import guided

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
APPS_JS = STATIC_DIR / "extensions" / "apps"


def _run_node(script: str, *, env_extra: dict[str, str] | None = None, tz: str = "UTC") -> dict:
    env = {**os.environ, "TZ": tz, **(env_extra or {})}
    completed = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=STATIC_DIR,
        env=env,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def _setup_client(tmp_path: Path, **overrides):
    token_file = tmp_path / "token"
    token = "synthetic-token-with-enough-length"
    token_file.write_text(token, encoding="utf-8")
    settings = SimpleNamespace(gui_allow_launch=overrides.pop("allow_launch", True))
    services = SimpleNamespace(settings=settings, executors=SimpleNamespace(document_policy=None), **overrides)
    app = FastAPI()
    app.state.gui_token_file = token_file

    @app.exception_handler(ServiceError)
    async def service_error(request, exc):
        return JSONResponse(status_code=exc.status, content={"detail": exc.to_payload()})

    router = APIRouter(prefix="/gui/api", dependencies=[Depends(require_token), Depends(require_json)])
    add_setup_routes(router, services)
    app.include_router(router)
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    return TestClient(app), headers


@pytest.mark.parametrize("app,step,command", [
    ("codex-acp", "install", ["npm", "install", "-g", "@agentclientprotocol/codex-acp@2.12.0"]),
    ("agy", "install", ["powershell", "-NoProfile", "-Command", "irm https://antigravity.google/cli/install.ps1 | iex"]),
    ("agy", "login", ["agy", "login"]),
    ("agy", "notice", ["agy"]),
])
def test_new_fixed_setup_commands_have_verified_sources_and_dates(app, step, command):
    plan = guided.step_plan(app, step)
    assert plan["command"] == command
    assert plan["source"].startswith("https://")
    assert plan["source_date"] == "2026-12-12"


def test_guide_step_rechecks_with_synthetic_console_for_agy_and_codex_acp(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCAL_DIR", str(tmp_path))
    monkeypatch.setattr(guided.launch_safety, "launch_environment", lambda: {"SAFE": "1"})
    seen = []

    class Child:
        def wait(self):
            return 0

    def fake_launcher(argv, **kwargs):
        seen.append(("launch", argv, kwargs["shell"], kwargs["creationflags"]))
        return Child()

    def fake_detector(**kwargs):
        seen.append(("detect", kwargs))
        return {"ok": True}

    agy_result = guided.guide_step("agy", "notice", launcher=fake_launcher, detector=fake_detector, system="Windows")
    assert agy_result["plan"]["command"] == ["agy"]
    assert ("detect", {"context": "packaged_process", "include_antigravity": True}) in seen

    acp_result = guided.guide_step("codex-acp", "install", launcher=fake_launcher, detector=fake_detector, system="Windows")
    assert acp_result["plan"]["command"] == ["npm", "install", "-g", "@agentclientprotocol/codex-acp@2.12.0"]
    assert ("detect", {"context": "packaged_process", "include_antigravity": False}) in seen


def test_setup_api_exposes_new_plans_and_help_links_and_rejects_client_commands(tmp_path):
    launched = []
    client, headers = _setup_client(
        tmp_path,
        setup_system="Windows",
        setup_guide=lambda app, step, **kw: launched.append((app, step, bool(kw.get("evidence")))) or {
            "plan": guided.step_plan(app, step),
            "console_id": "c1",
            "state": "open",
        },
    )
    status = client.get("/gui/api/setup/status", headers=headers)
    assert status.status_code == 200
    body = status.json()
    for tool_id in ("claude_cli", "codex_cli", "codex_acp", "copilot_cli", "antigravity_cli"):
        assert tool_id in body["plans"]
        assert body["help_links"][tool_id].startswith("https://")
    assert set(TOOL_TO_APP) == set(APP_STEPS)
    assert set(HELP_LINKS) >= set(TOOL_TO_APP)
    assert body["help_links"]["ollama"] == "https://docs.ollama.com/windows"
    assert "ollama" not in body["plans"]

    for tool_id, step in (("antigravity_cli", "notice"), ("antigravity_cli", "install"),
                          ("antigravity_cli", "login"), ("codex_acp", "install")):
        resp = client.post("/gui/api/setup/console", headers=headers, json={"id": tool_id, "step": step})
        assert resp.status_code == 202
        assert resp.json()["plan"]["command"] == guided.step_plan(TOOL_TO_APP[tool_id], step)["command"]
    assert len(launched) == 4 and all(item[2] for item in launched)

    rejected_cmd = client.post("/gui/api/setup/console", headers=headers,
                               json={"id": "ollama", "step": "install", "command": ["echo", "bad"]})
    assert rejected_cmd.status_code == 422
    rejected_step = client.post("/gui/api/setup/console", headers=headers, json={"id": "ollama", "step": "install"})
    assert rejected_step.status_code == 400


@needs_node
@pytest.mark.parametrize("lang,expected_state", [
    ("en", "One step left: open Antigravity once and accept its notice"),
    ("es", "Falta un paso: abrir Antigravity una vez y aceptar su aviso"),
])
def test_agy_signed_in_notice_pending_never_says_sign_in_needed(lang, expected_state):
    out = _run_node(f"""
      Object.defineProperty(globalThis, "navigator", {{ value: {{ language: {json.dumps(lang)} }}, configurable: true }});
      const {{ setLanguage }} = await import({json.dumps((STATIC_DIR / "js" / "i18n.js").as_uri())});
      setLanguage({json.dumps(lang)});
      const m = await import({json.dumps((APPS_JS / "model.js").as_uri())});
      const row = {{
        id: "antigravity_cli", kind: "executor", installed: true, session: "signed_in",
        enabled: true, notice_accepted: false, available: false, reason: "notice_not_accepted", missing_step: "enable",
      }};
      const plans = {{ antigravity_cli: {{ notice: {{ command: ["agy"], source: "https://antigravity.google/docs/cli/install", source_date: "2026-12-12" }} }} }};
      const out = [];
      for (const act of [null, {{ id: "antigravity_cli", state: "ready" }}, {{ id: "antigravity_cli", state: "active", activated_at: "2026-12-12T00:00:00Z" }}]) {{
        for (const mode of ["simple", "advanced"]) {{
          const view = m.buildAppsView({{ connections: [row] }}, {{ plans }}, mode, act ? {{ executors: [act] }} : null, true);
          const item = view.executors[0];
          out.push({{ mode, act: act?.state || null, simpleState: item.simpleState, simpleStep: item.simpleStep,
            kind: item.action?.kind, step: item.action?.step, tech: item.technicalCommand }});
        }}
      }}
      console.log(JSON.stringify({{ cases: out, summary: m.doItForMeSummary("antigravity_cli", "notice") }}));
    """)
    for case in out["cases"]:
        assert "Sign in needed" not in case["simpleState"] and "Falta iniciar sesión" not in case["simpleState"]
        if case["act"] == "ready":
            assert case["simpleState"] == ("Activation needed" if lang == "en" else "Falta activar")
            assert case["simpleStep"] == "activate"
            assert case["kind"] == "enable_executor" and case.get("step") is None
            assert case.get("tech") is None
        else:
            assert case["simpleState"] == expected_state
            assert case["simpleStep"] == "notice"
            assert case["kind"] == "console" and case["step"] == "notice"
            assert case["tech"] == "agy"
    assert "antigravity" in out["summary"].lower()


@needs_node
def test_do_it_for_me_summaries_guide_me_and_catalog_in_en_and_es():
    for lang in ("en", "es"):
        out = _run_node(f"""
          Object.defineProperty(globalThis, "navigator", {{ value: {{ language: {json.dumps(lang)} }}, configurable: true }});
          const {{ setLanguage }} = await import({json.dumps((STATIC_DIR / "js" / "i18n.js").as_uri())});
          setLanguage({json.dumps(lang)});
          const m = await import({json.dumps((APPS_JS / "model.js").as_uri())});
          const status = {{
            plans: {{
              claude_cli: {{ install: {{ command: ["winget", "install", "Anthropic.ClaudeCode"], source: "https://support.claude.com/", source_date: "2026-11-19" }} }},
              antigravity_cli: {{ install: {{ command: ["powershell", "-NoProfile", "-Command", "irm https://antigravity.google/cli/install.ps1 | iex"], source: "https://antigravity.google/docs/getting-started?tab=cli", source_date: "2026-12-12" }} }},
              codex_acp: {{ install: {{ command: ["npm", "install", "-g", "@agentclientprotocol/codex-acp@2.12.0"], source: "https://www.npmjs.com/package/@agentclientprotocol/codex-acp", source_date: "2026-12-12" }} }},
            }},
            help_links: {{ antigravity_cli: "https://antigravity.google/docs/cli", ollama: "https://docs.ollama.com/windows", copilot_cli: "https://docs.github.com/en/copilot/how-tos/copilot-cli" }},
          }};
          const emptyView = m.buildAppsView({{ connections: [] }}, status, "simple");
          const readyAllView = m.buildAppsView({{ connections: [
            {{ id: "claude_cli", kind: "executor", installed: true, available: true }},
            {{ id: "antigravity_cli", kind: "executor", installed: true, available: true }},
            {{ id: "copilot_cli", kind: "executor", installed: true, available: true }},
            {{ id: "codex_cli", kind: "executor", installed: true, available: true }},
            {{ id: "ollama", kind: "model", reachable: true, available: true }},
          ] }}, status, "simple");
          const acpSimple = m.missingAction({{ id: "codex_acp", installed: false, available: false, missing_step: "install" }}, "executor", status, "simple");
          const guideInstall = m.guideMeView({{ id: "antigravity_cli", label: "Antigravity (agy)", action: {{ step: "install" }} }}, status);
          const guideLogin = m.guideMeView({{ id: "copilot_cli", label: "GitHub Copilot CLI", action: {{ step: "login" }} }}, status);
          const guideNotice = m.guideMeView({{ id: "antigravity_cli", label: "Antigravity (agy)", action: {{ step: "notice" }} }}, status);
          console.log(JSON.stringify({{
            catalogIds: emptyView.installCatalog.map((item) => item.id),
            catalog: emptyView.installCatalog,
            readyCatalogCount: readyAllView.installCatalog.length,
            agySummary: m.doItForMeSummary("antigravity_cli", "install"),
            acpSimple,
            guides: {{ install: guideInstall, login: guideLogin, notice: guideNotice }},
            ollamaRow: m.buildAppsView({{ connections: [{{ id: "ollama", kind: "model", installed: false, reachable: false, available: false, missing_step: "install" }}] }}, status, "simple").models[0],
          }}));
        """)
        assert out["catalogIds"] == ["claude_cli", "antigravity_cli", "copilot_cli", "codex_cli", "ollama"]
        assert out["readyCatalogCount"] == 0
        assert out["acpSimple"]["kind"] == "console" and "commandText" not in out["acpSimple"]
        assert "Google" in out["agySummary"]
        assert out["ollamaRow"]["action"]["kind"] == "guide"
        assert "step" not in out["ollamaRow"]["action"]
        assert out["ollamaRow"]["technicalCommand"] is None
        for guide in out["guides"].values():
            assert 1 <= len(guide["steps"]) <= 4
            assert guide["helpUrl"].startswith("https://")
            assert all(step.endswith(".") for step in guide["steps"])
        by_id = {entry["id"]: entry for entry in out["catalog"]}
        assert by_id["ollama"]["action"]["kind"] == "guide"
        assert by_id["ollama"]["helpUrl"] == "https://docs.ollama.com/windows"
        assert all("noticeText" not in entry for entry in by_id.values())
        if lang == "en":
            assert by_id["claude_cli"]["priceLabel"] == "Paid"
            assert all(by_id[k]["priceLabel"] == "Has a free plan" for k in ("antigravity_cli", "copilot_cli", "codex_cli", "ollama"))
            assert all(entry["summaryLine"] == " · ".join((entry["description"], entry["priceLabel"], entry["accountLabel"])) for entry in by_id.values())
        else:
            assert by_id["claude_cli"]["priceLabel"] == "De pago"
            assert all(by_id[k]["priceLabel"] == "Tiene plan gratis" for k in ("antigravity_cli", "copilot_cli", "codex_cli", "ollama"))
            assert all(entry["summaryLine"] == " · ".join((entry["description"], entry["priceLabel"], entry["accountLabel"])) for entry in by_id.values())


@needs_node
def test_local_time_converts_utc_timestamps_in_activation_and_paused_until():
    out = _run_node(f"""
      Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "es-ES" }}, configurable: true }});
      const {{ setLanguage }} = await import({json.dumps((STATIC_DIR / "js" / "i18n.js").as_uri())});
      setLanguage("es");
      const act = await import({json.dumps((APPS_JS / "activation-model.js").as_uri())});
      const model = await import({json.dumps((APPS_JS / "model.js").as_uri())});
      const active = act.activationView({{ id: "claude_cli" }}, {{ state: "active", activated_at: "2026-11-22T03:03:00+00:00" }});
      const paused = (paused_until) => model.buildAppsView({{
        connections: [{{ id: "claude_cli", kind: "executor", installed: true, available: false, reason: "paused_other", paused_until }}],
      }}, null, "advanced").executors[0].action.detail;
      console.log(JSON.stringify({{ detail: active.detail, utcPaused: paused("2026-12-12T05:30:00Z"), localPaused: paused("2026-12-12T23:30:00") }}));
    """, tz="America/Mexico_City")
    assert out["detail"] == "Activado por ti el 2026-11-21 21:03"
    assert out["utcPaused"] == "En pausa hasta 11/12/2026, 23:30:00. Después pulsa «Volver a comprobar»."
    assert out["localPaused"] == "En pausa hasta 12/12/2026, 23:30:00. Después pulsa «Volver a comprobar»."


@needs_edge
def test_in_edge_simple_mode_do_it_for_me_guide_me_catalog_and_rwd(tmp_path):
    page = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>t54a</title><link rel="icon" href="data:,">
<link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/extensions/apps/style.css"><div id="root"></div>
<script type="module">
  import { setCurrentMode } from "/js/gui-mode.js";
  import { setLanguage } from "/js/i18n.js";
  import { AppsView } from "/extensions/apps/index.js";
  import { render, html } from "/vendor/htm-preact-standalone.module.js";
  setCurrentMode("simple"); setLanguage("es");
  window.__calls = [];
  window.__fixed = false;
  window.fetch = async (path, options = {}) => {
    const url = String(path);
    const body = options.body ? JSON.parse(options.body) : null;
    window.__calls.push({ url, method: options.method || "GET", body });
    if (url.includes("/connections?cached=1") || url.endsWith("/connections")) {
      return { ok: true, status: 200, json: async () => ({ connections: [
        { id: "antigravity_cli", kind: "executor", measured: true, installed: true, session: "signed_in", enabled: true, notice_accepted: false, available: false, reason: "notice_not_accepted", missing_step: "enable", checked_at: "2026-12-12T01:00:00Z" },
        { id: "claude_cli", kind: "executor", measured: true, installed: false, available: false, reason: "not_installed", missing_step: "install", checked_at: "2026-12-12T01:00:00Z" },
        { id: "codex_acp", kind: "executor", measured: true, installed: false, compatible: false, available: false, reason: "not_installed", missing_step: "install", checked_at: "2026-12-12T01:00:00Z" },
        { id: "ollama", kind: "model", measured: true, reachable: false, available: false, reason: "unreachable", checked_at: "2026-12-12T01:00:00Z" },
      ] }) };
    }
    if (url.includes("/setup/status")) {
      return { ok: true, status: 200, json: async () => ({
        allow_launch: true, console_supported: true, permissions: {},
        plans: {
          antigravity_cli: {
            notice: { command: ["agy"], source: "https://antigravity.google/docs/cli/install", source_date: "2026-12-12" },
            install: { command: ["powershell", "-NoProfile", "-Command", "irm https://antigravity.google/cli/install.ps1 | iex"], source: "https://antigravity.google/docs/getting-started?tab=cli", source_date: "2026-12-12" },
          },
          claude_cli: { install: { command: ["winget", "install", "Anthropic.ClaudeCode"], source: "https://support.claude.com/en/articles/14554922-claude-code-user-faq", source_date: "2026-11-19" } },
          codex_acp: { install: { command: ["npm", "install", "-g", "@agentclientprotocol/codex-acp@2.12.0"], source: "https://www.npmjs.com/package/@agentclientprotocol/codex-acp", source_date: "2026-12-12" } },
          copilot_cli: { install: { command: ["winget", "install", "GitHub.Copilot"], source: "https://docs.github.com/en/copilot", source_date: "2026-11-19" } },
          codex_cli: { install: { command: ["npm", "install", "-g", "@openai/codex"], source: "https://github.com/openai/codex", source_date: "2026-11-19" } },
        },
        help_links: {
          antigravity_cli: "https://antigravity.google/docs/cli",
          claude_cli: "https://code.claude.com/docs",
          codex_acp: "https://www.npmjs.com/package/@agentclientprotocol/codex-acp",
          copilot_cli: "https://docs.github.com/en/copilot/how-tos/copilot-cli",
          codex_cli: "https://developers.openai.com/codex/quickstart?setup=cli",
          ollama: "https://docs.ollama.com/windows",
        },
      }) };
    }
    if (url.includes("/connections/antigravity_cli/check")) {
      return { ok: true, status: 200, json: async () => (window.__fixed
        ? { id: "antigravity_cli", kind: "executor", measured: true, installed: true, session: "signed_in", enabled: true, notice_accepted: true, available: true, checked_at: "2026-12-12T01:05:00Z" }
        : { id: "antigravity_cli", kind: "executor", measured: true, installed: true, session: "signed_in", enabled: true, notice_accepted: false, available: false, reason: "notice_not_accepted", missing_step: "enable", checked_at: "2026-12-12T01:02:00Z" }) };
    }
    if (url.includes("/connections/") && url.includes("/check")) {
      const m = url.match(/connections\\/([^/]+)\\/check/);
      const id = m ? decodeURIComponent(m[1]) : "claude_cli";
      return { ok: true, status: 200, json: async () => ({ id, kind: id === "ollama" ? "model" : "executor", measured: true, installed: false, available: false, reason: "not_installed", missing_step: "install" }) };
    }
    if (url.endsWith("/setup/console") && options.method === "POST") {
      return { ok: true, status: 202, json: async () => ({ ok: true, console_id: "c1", state: "open", plan: { command: ["agy"] } }) };
    }
    if (url.endsWith("/setup/console")) {
      window.__fixed = true;
      return { ok: true, status: 200, json: async () => ({ console_id: "c1", state: "closed", console_exit_code: 0 }) };
    }
    if (url.includes("/executors/activations")) return { ok: true, status: 200, json: async () => ({ executors: [{ id: "antigravity_cli", state: "active", activated_at: "2026-11-22T03:03:00+00:00" }] }) };
    if (url.includes("/connections/discovery")) return { ok: true, status: 200, json: async () => ({ answer: "accepted", allowed: true, presets: [], reads: {} }) };
    if (url.includes("/composer/options")) return { ok: true, status: 200, json: async () => ({ options: [] }) };
    return { ok: true, status: 200, json: async () => ({}) };
  };
  render(html`<${AppsView} token="fake" />`, document.getElementById("root"));
</script>"""
    (tmp_path / "t54a.html").write_text(page, encoding="utf-8")

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"   # one connection for many files, as in CI-T16: with one per file Edge can lose one

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css", ".html": "text/html"}.get(Path(str(path)).suffix.lower()) \
                or super().guess_type(path)

        def do_GET(self):
            if self.path == "/t54a.html":
                body = (tmp_path / "t54a.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            super().do_GET()

        def log_message(self, *args):
            pass

    server = EdgeServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(STATIC_DIR)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    script = EDGE_CLOSE_JS + r"""
      import { spawn } from "node:child_process";
      import { createServer } from "node:net";
      const [url, edge, profile] = process.argv.slice(1);
      const port = await new Promise(resolve => {
        const probe = createServer();
        probe.listen(0, "127.0.0.1", () => { const value = probe.address().port; probe.close(() => resolve(value)); });
      });
      const browser = spawn(edge, ["--headless=new", "--disable-gpu", "--no-first-run",
        `--remote-debugging-port=${port}`, "--remote-debugging-address=127.0.0.1",
        `--user-data-dir=${profile}`, "about:blank"], {stdio: "ignore"});
      let ws;
      try {
        let ready;
        for (let i = 0; i < 150 && !ready; i++) {
          try { ready = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); }
          catch { await new Promise(resolve => setTimeout(resolve, 100)); }
        }
        if (!ready) throw new Error("Edge did not open its debugging port");
        const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, {method: "PUT"})).json();
        ws = new WebSocket(target.webSocketDebuggerUrl);
        await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
        let next = 0; const pending = new Map(); const problems = [];
        ws.onmessage = ({data}) => {
          const m = JSON.parse(data);
          if (pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
          else if (m.method === "Runtime.exceptionThrown") problems.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
          else if (m.method === "Log.entryAdded" && m.params.entry.level === "error") problems.push(m.params.entry.text + " " + (m.params.entry.url || ""));
        };
        const send = (method, params = {}) => new Promise(resolve => { const id = ++next; pending.set(id, resolve);
          ws.send(JSON.stringify({id, method, params})); }).then(m => { if (m.error) throw new Error(method + ": " + m.error.message); return m.result; });
        const evaluate = async expression => (await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true})).result.value;
        await send("Page.enable"); await send("Runtime.enable"); await send("Log.enable");
        await send("Emulation.setDeviceMetricsOverride", {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
        await send("Page.navigate", {url});
        const until = async (expr, label) => {
          const deadline = Date.now() + 20000;
          while (Date.now() < deadline) {
            if (await evaluate(expr)) return;
            await new Promise(resolve => setTimeout(resolve, 50));
          }
          throw new Error("timeout waiting for " + label + " | problems: " + problems.join("; "));
        };
        await until(`document.querySelector(".apps-view")?.getAttribute("aria-busy") === "false" && document.querySelectorAll(".apps-card").length === 4 && document.querySelectorAll(".apps-catalog-card").length === 4`, "cards and catalog");

        const cardBy = (label) => `[...document.querySelectorAll(".apps-card")].find(c => c.querySelector(".apps-card-name")?.textContent === ${JSON.stringify(label)})`;
        const agyTextBefore = await evaluate(`(${cardBy("Antigravity")}).textContent`);
        const phoneOverflow = await evaluate(`document.documentElement.scrollWidth - window.innerWidth`);
        const minBtnHeight390 = await evaluate(`Math.min(...[...document.querySelectorAll(".apps-simple-guided .btn, .apps-catalog-card .btn")].map(b => b.getBoundingClientRect().height))`);

        // Click "Guíame" on the Claude card and walk 4 steps to reach "Dónde preguntar".
        await evaluate(`(${cardBy("Claude")}).querySelectorAll(".apps-simple-guided button").forEach(b => { if (b.textContent.trim() === "Guíame") b.click(); })`);
        for (let step = 0; step < 4; step++) {
          await until(`(${cardBy("Claude")}).querySelector(".apps-guide") && !(${cardBy("Claude")}).querySelector(".apps-guide button").disabled`, "guide step " + step);
          await evaluate(`(${cardBy("Claude")}).querySelector(".apps-guide button").click()`);
        }
        await until(`Boolean((${cardBy("Claude")}).querySelector(".apps-guide a"))`, "where to ask link");
        const whereToAsk = await evaluate(`(() => { const a = (${cardBy("Claude")}).querySelector(".apps-guide a"); return { text: a.textContent.trim(), href: a.getAttribute("href"), target: a.getAttribute("target") }; })()`);

        // Click "Hazlo por mí" on Antigravity card: plain summary first, no console POST before confirm.
        const postsBeforeConfirm = await evaluate(`window.__calls.filter(c => c.url.endsWith("/setup/console") && c.method === "POST").length`);
        await evaluate(`(${cardBy("Antigravity")}).querySelector(".apps-simple-guided button").click()`);
        await until(`Boolean((${cardBy("Antigravity")}).querySelector(".apps-confirm-summary"))`, "plain confirm summary");
        const confirmSummary = await evaluate(`(${cardBy("Antigravity")}).querySelector(".apps-confirm-summary").textContent`);
        await evaluate(`(${cardBy("Antigravity")}).querySelector(".apps-confirm button").click()`);
        await until(`window.__fixed && /Lista/.test((${cardBy("Antigravity")}).textContent)`, "agy resolved after console close");

        // Switch to desktop 1280px and verify Details holds technical command for Claude.
        await send("Emulation.setDeviceMetricsOverride", {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
        await evaluate(`(${cardBy("Claude")}).querySelector("details.apps-card-details").open = true`);
        await evaluate(`(${cardBy("Claude")}).querySelector("details.apps-tech-details").open = true`);
        const desktopOverflow = await evaluate(`document.documentElement.scrollWidth - window.innerWidth`);
        const techCommand = await evaluate(`(${cardBy("Claude")}).querySelector(".apps-tech-details").textContent`);
        const consolePosts = await evaluate(`window.__calls.filter(c => c.url.endsWith("/setup/console") && c.method === "POST")`);
        const claudeChecks = await evaluate(`window.__calls.filter(c => c.url.includes("/connections/claude_cli/check?retry=1")).length`);

        console.log(JSON.stringify({
          problems, agyTextBefore, phoneOverflow, minBtnHeight390, desktopOverflow,
          whereToAsk, postsBeforeConfirm, confirmSummary, consolePosts, claudeChecks, techCommand,
        }));
      } finally { ws?.close(); await closeEdge(browser, port); }
    """
    try:
        done = subprocess.run(
            [NODE, "--input-type=module", "-e", script, f"http://127.0.0.1:{server.server_address[1]}/t54a.html",
             str(EDGE), str(tmp_path / "edge-profile")],
            capture_output=True, text=True, encoding="utf-8", timeout=150, env=os.environ.copy(),
        )
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["problems"] == []
    assert "Falta un paso: abrir Antigravity una vez y aceptar su aviso" in out["agyTextBefore"]
    assert "Falta iniciar sesión" not in out["agyTextBefore"]
    assert out["phoneOverflow"] <= 0 and out["desktopOverflow"] <= 0
    assert out["minBtnHeight390"] >= 44
    assert out["postsBeforeConfirm"] == 0
    assert out["consolePosts"][0]["body"] == {"id": "antigravity_cli", "step": "notice", "language": "es"}
    assert "antigravity" in out["confirmSummary"].lower()
    assert out["whereToAsk"] == {"text": "Dónde preguntar", "href": "https://code.claude.com/docs", "target": None}
    assert out["claudeChecks"] >= 4
    assert "winget install Anthropic.ClaudeCode" in out["techCommand"]
