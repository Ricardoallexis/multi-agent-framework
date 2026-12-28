# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T30: guided console instructions in EN/ES, waiting state without repeat prompt, and recheck-driven outcome."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from multiagent.gui import STATIC_DIR
from multiagent.gui.security import require_json, require_token
from multiagent.gui.setup_api import add_setup_routes
from multiagent.services.errors import ServiceError
from multiagent.setup import guided

APPS = STATIC_DIR / "extensions" / "apps"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _node(script: str, language: str = "en-US"):
    nav = ["--import", f"data:text/javascript,Object.defineProperty(globalThis,'navigator',{{value:{{language:{json.dumps(language)}}},configurable:true}})"]
    run = subprocess.run([NODE, *nav, "--input-type=module", "-e", script], capture_output=True, text=True,
                         encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def _setup_client(tmp_path: Path, **overrides):
    token_file = tmp_path / "gui-token"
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


@pytest.mark.parametrize("language", ["en", "es"])
@pytest.mark.parametrize("app,step", [("codex", "install"), ("codex", "login"), ("agy", "notice")])
def test_console_prints_what_to_do_how_to_know_finished_and_close_message_in_app_language(
    monkeypatch, capsys, language, app, step,
):
    monkeypatch.setattr(guided.launch_safety, "launch_environment", lambda: {"SAFE": "1"})
    prompts = []
    ran = []

    def wait(msg):
        prompts.append((msg, capsys.readouterr().out))

    def run(argv, **kwargs):
        ran.append((argv, kwargs))
        return SimpleNamespace(returncode=0)

    expected_cmd = guided.step_plan(app, step)["command"]
    code = guided.console_step(
        app,
        step,
        wait=wait,
        run=run,
        find=lambda name: f"C:/fake/{name}.exe",
        language=language,
    )
    tail_out = capsys.readouterr().out
    assert code == 0
    assert len(prompts) == 2
    assert ran[0][0] == [f"C:/fake/{expected_cmd[0]}.exe", *expected_cmd[1:]]
    assert ran[0][1]["shell"] is False

    before_text = prompts[0][1] + prompts[0][0]
    after_text = prompts[1][1] + prompts[1][0] + tail_out
    all_text = before_text + "\n" + after_text

    assert "exit code" not in all_text.lower()
    assert "código de salida" not in all_text.lower()
    if language == "es":
        assert "Qué hacer:" in before_text
        assert "Cómo saber que terminó:" in before_text
        assert "Ya puedes cerrar esta ventana" in after_text
    else:
        assert "What to do:" in before_text
        assert "How to know when it finishes:" in before_text
        assert "You can close this window now" in after_text


@pytest.mark.parametrize("language", ["en", "es"])
def test_missing_prerequisite_still_tells_person_they_can_close_in_language(capsys, language):
    waits = []
    code = guided.console_step(
        "codex",
        "install",
        wait=waits.append,
        run=lambda *a, **kw: pytest.fail("must not run"),
        find=lambda _: None,
        language=language,
    )
    out = capsys.readouterr().out + "\n" + "\n".join(waits)
    assert code == 1 and len(waits) == 2
    if language == "es":
        assert "Ya puedes cerrar esta ventana" in out
    else:
        assert "You can close this window now" in out


def test_guide_step_and_main_forward_language_without_changing_console_command(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCAL_DIR", str(tmp_path))
    monkeypatch.setattr(guided.launch_safety, "launch_environment", lambda: {"SAFE": "1"})
    launched = []

    class Child:
        def wait(self):
            return 0

    def fake_launcher(argv, **kwargs):
        launched.append((argv, kwargs))
        return Child()

    result = guided.guide_step(
        "codex",
        "login",
        launcher=fake_launcher,
        detector=lambda **kw: {"contexts": {kw["context"]: {"state": "measured"}}},
        system="Windows",
        language="es",
    )
    assert result["plan"]["command"] == ["codex", "login"]
    argv, kwargs = launched[0]
    assert argv[1:] == ["-m", "multiagent.setup.guided", "--console", "codex", "login"]
    assert kwargs["env"][guided.LANGUAGE_ENV] == "es"

    # When _main starts inside the console, it reads MAF_SETUP_LANGUAGE and runs console_step in Spanish.
    monkeypatch.setenv(guided.LANGUAGE_ENV, "es")
    called = []
    monkeypatch.setattr(guided, "console_step", lambda app, step, **kw: called.append((app, step, kw)) or 0)
    assert guided._main(["--console", "codex", "login"]) == 0
    assert called == [("codex", "login", {"language": "es"})]


def test_setup_api_accepts_and_forwards_language_and_rejects_invalid_values(tmp_path):
    seen = []
    client, headers = _setup_client(
        tmp_path,
        setup_system="Windows",
        setup_guide=lambda app, step, **kw: seen.append((app, step, kw)) or {
            "plan": guided.step_plan(app, step),
            "console_id": "c1",
            "state": "open",
        },
    )
    for lang in ("es", "en"):
        resp = client.post("/gui/api/setup/console", headers=headers,
                           json={"id": "codex_cli", "step": "login", "language": lang})
        assert resp.status_code == 202
    assert seen[0][2]["language"] == "es"
    assert seen[1][2]["language"] == "en"

    # Omitting language remains valid for older callers.
    resp_none = client.post("/gui/api/setup/console", headers=headers, json={"id": "codex_cli", "step": "login"})
    assert resp_none.status_code == 202
    assert "language" not in seen[2][2]

    invalid_lang = client.post("/gui/api/setup/console", headers=headers,
                               json={"id": "codex_cli", "step": "login", "language": "fr"})
    assert invalid_lang.status_code == 422


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_model_never_treats_missing_code_or_close_x_as_success(lang):
    out = _node(f"""
      const {{ setLanguage }} = await import({json.dumps((STATIC_DIR / "js" / "i18n.js").as_uri())});
      setLanguage({json.dumps(lang)});
      const model = await import({json.dumps((APPS / "model.js").as_uri())});
      console.log(JSON.stringify({{
        signInNull: model.showSignInAfterConsole("install", {{ console_exit_code: null }}),
        signInMissing: model.showSignInAfterConsole("install", {{}}),
        signInCloseX: model.showSignInAfterConsole("install", {{ console_exit_code: 3221225786 }}),
        signInStillUninstalled: model.showSignInAfterConsole("install", {{ console_exit_code: 0, recheckRow: {{ installed: false, available: false }} }}),
        signInAlreadyReady: model.showSignInAfterConsole("install", {{ console_exit_code: 0, recheckRow: {{ installed: true, available: true }} }}),
        signInNeedsLogin: model.showSignInAfterConsole("install", {{ console_exit_code: 0, recheckRow: {{ installed: true, available: false, missing_step: "session" }} }}),
        closeXNotInstalled: model.consoleOutcome("install", {{ state: "closed", console_exit_code: 3221225786 }},
          {{ id: "codex_cli", installed: false, available: false, missing_step: "install", reason: "not_installed" }}, "Codex CLI"),
        closeXButReady: model.consoleOutcome("login", {{ state: "closed", console_exit_code: 3221225786 }},
          {{ id: "codex_cli", installed: true, session: "signed_in", available: true }}, "Codex CLI"),
        zeroExitStillMissingSession: model.consoleOutcome("install", {{ state: "closed", console_exit_code: 0 }},
          {{ id: "codex_cli", installed: true, session: "signed_out", available: false, missing_step: "session", reason: "session_missing" }}, "Codex CLI"),
        noCodeNoRecheck: model.consoleOutcome("login", {{ state: "closed", console_exit_code: null }}, null, "Codex CLI"),
        noCodeButReady: model.consoleOutcome("login", {{ state: "closed", console_exit_code: null }},
          {{ id: "codex_cli", installed: true, session: "signed_in", available: true }}, "Codex CLI"),
      }}));
    """, language=lang)
    assert out["signInNull"] is False
    assert out["signInMissing"] is False
    assert out["signInCloseX"] is False
    assert out["signInStillUninstalled"] is False
    assert out["signInAlreadyReady"] is False
    assert out["signInNeedsLogin"] is True

    # Closing with X (3221225786) when still not installed is never green, names what is missing + what to click,
    # and keeps exit code only in detailsText.
    x_fail = out["closeXNotInstalled"]
    assert x_fail["tone"] != "ok"
    assert "3221225786" not in x_fail["text"]
    assert "exit code" not in x_fail["text"].lower()
    assert "3221225786" in x_fail["detailsText"]

    # Closing with X when recheck confirms ready IS green, with exit code only in detailsText.
    x_ready = out["closeXButReady"]
    assert x_ready["tone"] == "ok"
    assert "3221225786" not in x_ready["text"]
    assert "exit code" not in x_ready["text"].lower()
    assert "3221225786" in x_ready["detailsText"]

    # Exit code 0 when still missing a step is NOT green, and names what to do next.
    zero_partial = out["zeroExitStillMissingSession"]
    assert zero_partial["tone"] != "ok"
    assert "exit code" not in zero_partial["text"].lower()

    # Missing code + failed recheck is NOT green and does not fabricate code 0.
    no_code_fail = out["noCodeNoRecheck"]
    assert no_code_fail["tone"] != "ok"
    assert "0" not in no_code_fail["detailsText"]
    assert out["noCodeButReady"]["tone"] == "ok"
    assert "0" not in out["noCodeButReady"]["detailsText"]

    if lang == "es":
        assert "no está instalada" in x_fail["text"] and "Hazlo por mí" in x_fail["text"]
        assert "Código de salida: 3221225786" == x_fail["detailsText"]
        assert "quedó lista" in x_ready["text"]
        assert "falta iniciar sesión" in zero_partial["text"]
    else:
        assert "not installed" in x_fail["text"] and "Do it for me" in x_fail["text"]
        assert "Exit code: 3221225786" == x_fail["detailsText"]
        assert "is ready" in x_ready["text"]
        assert "sign-in is still missing" in zero_partial["text"]


def _console_component_module(tmp_path: Path) -> Path:
    source = (APPS / "index.js").read_text(encoding="utf-8")
    source = re.sub(r"^import .*?;[^\r\n]*\r?\n", "", source, flags=re.M)
    source = source.replace("export function AppsView(", "function AppsView(")
    prefix = f"""
import {{ html }} from {json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())};
import {{ currentLanguage, setLanguage, t }} from {json.dumps((STATIC_DIR / "js" / "i18n.js").as_uri())};
import {{ buildAppsView, canShowAllReady, checkAnswered, checkStarted, checksWait, consoleOutcome, defaultModelEffort, doItForMeSummary, draftModelKey, draftModelView, draftReasonText, effortCheckModels, effortCheckQuota, executableErrorText, executableOutcome, groupModelsByType, guideMeView, helpUrlFor, markRows, newChecks, rowsToCheck, runRowChecks, safeHttpsUrl, showSignInAfterConsole }} from {json.dumps((APPS / "model.js").as_uri())};
const useState = (initial) => {{
  const value = globalThis.__states[globalThis.__hook++];
  return [value === undefined ? initial : value, (next) => globalThis.__set.push(next)];
}};
const useEffect = () => {{}};
const useRef = (initial) => ({{ current: initial }});
class ApiError extends Error {{ constructor(fields) {{ super(fields.message || ""); Object.assign(this, fields); }} }}
const apiGet = async () => ({{}});
const apiPost = async (path, token, body) => {{ globalThis.__posts.push({{ path, body }}); return globalThis.__postAnswer || {{ console_id: "c1", state: "open" }}; }};
const apiPut = async () => ({{}});
const registerHelp = () => {{}};
const registerView = () => {{}};
const currentMode = () => "simple";
const Help = () => null;
const helpFor = (topic) => ({{ "data-topic": topic }});
const errorText = (error) => String(error);
const fmtDate = (value) => value;
const StatusChip = () => null;
const Tabs = () => null;
const Wait = () => null;
const HELP = {{}};
const activationNote = () => ({{}});
const stopAllConfirmText = () => "";
const AgentsSection = () => null;
const RecipeSection = () => null;
const AcpPanel = () => null;
const AcpProbeButton = () => null;
const DiscoveryCard = () => null;
const DISCOVERY_PATH = "/gui/api/connections/discovery";
const isUnanswered = () => false;
const activateExecutor = async () => ({{}});
const deactivateExecutor = async () => ({{}});
const requestActivation = async () => ({{}});
const stopAllExecutors = async () => ({{}});
"""
    path = tmp_path / "ux-t30-apps.mjs"
    path.write_text(prefix + source + "\nexport { ConsoleStep, ConsoleOutcome, ToolCard, setLanguage };\n", encoding="utf-8")
    return path


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_console_step_waiting_state_blocks_repeat_and_puts_exit_code_in_details(tmp_path, lang):
    module = _console_component_module(tmp_path)
    result = _node(f"""
      const mod = await import({json.dumps(module.as_uri())});
      const model = await import({json.dumps((APPS / "model.js").as_uri())});
      mod.setLanguage({json.dumps(lang)});
      const walk = (node, found = []) => {{
        if (Array.isArray(node)) {{ node.forEach((c) => walk(c, found)); return found; }}
        if (!node || typeof node !== "object") return found;
        found.push(node);
        if (node.type === mod.ConsoleOutcome) walk(mod.ConsoleOutcome(node.props), found);
        walk(node.props && node.props.children, found);
        return found;
      }};
      const textOf = (node) => walk(node).flatMap((n) => {{
        const kids = n.props?.children;
        return Array.isArray(kids) ? kids.filter((k) => typeof k === "string" || typeof k === "number")
          : (typeof kids === "string" || typeof kids === "number" ? [kids] : []);
      }}).map(String).join(" ");
      const item = {{ id: "codex_cli", label: "Codex CLI" }};
      const action = {{ kind: "console", step: "install", title: "Install", detail: "Install detail" }};

      // 1) While console window is open (phase=running, consoleId='c1'): shows waiting text and NO button.
      globalThis.__states = ["running", null, "install", null, "c1"];
      globalThis.__hook = 0; globalThis.__set = [];
      const openTree = mod.ConsoleStep({{ item, action, allowLaunch: true, consoleSupported: true, token: "t",
        onDone: async () => null, busyAny: true, onBusyChange: () => {{}}, compact: true, showTechnical: false }});
      const openButtons = walk(openTree).filter((n) => n.type === "button");
      const openText = textOf(openTree);

      // 2) Another ConsoleStep on the page while busyAny=true: button disabled and does not invite repeating.
      globalThis.__states = ["idle", null, null, null, null];
      globalThis.__hook = 0; globalThis.__set = [];
      const busyTree = mod.ConsoleStep({{ item, action, allowLaunch: true, consoleSupported: true, token: "t",
        onDone: async () => null, busyAny: true, onBusyChange: () => {{}}, compact: true, showTechnical: false }});
      const busyBtn = walk(busyTree).find((n) => n.type === "button");

      // 3) Confirm -> launch sends language in body.
      globalThis.__states = ["confirm", null, null, null, null];
      globalThis.__hook = 0; globalThis.__set = []; globalThis.__posts = [];
      const confirmTree = mod.ConsoleStep({{ item, action, allowLaunch: true, consoleSupported: true, token: "t",
        onDone: async () => null, busyAny: false, onBusyChange: () => {{}}, compact: true, showTechnical: false }});
      await walk(confirmTree).find((n) => n.type === "button").props.onClick();

      // 4) Closed with X (3221225786) when still not installed: NO .message.ok, exit code ONLY in <details>.
      globalThis.__states = ["idle", {{ state: "closed", console_exit_code: 3221225786,
        recheckRow: {{ id: "codex_cli", installed: false, available: false, missing_step: "install", reason: "not_installed" }} }},
        "install", null, null];
      globalThis.__hook = 0; globalThis.__set = [];
      const failedTree = mod.ConsoleStep({{ item, action, allowLaunch: true, consoleSupported: true, token: "t",
        onDone: async () => null, busyAny: false, onBusyChange: () => {{}}, compact: true, showTechnical: false }});
      const failedOk = walk(failedTree).filter((n) => String(n.props?.class || "").includes("ok"));
      const failedDetails = walk(failedTree).filter((n) => n.type === "details");
      const failedSummary = walk(failedDetails[0]).find((n) => n.type === "summary");
      const failedMainText = walk(failedTree).filter((n) => n.type === "p" && String(n.props?.class || "").includes("error"))
        .map(textOf).join(" ");

      // 5) Closed with X (3221225786) when recheck confirmed ready: .message.ok rendered, exit code only in <details>.
      globalThis.__states = ["idle", {{ state: "closed", console_exit_code: 3221225786,
        recheckRow: {{ id: "codex_cli", installed: true, session: "signed_in", available: true }} }},
        "login", null, null];
      globalThis.__hook = 0; globalThis.__set = [];
      const okTree = mod.ConsoleStep({{ item, action, allowLaunch: true, consoleSupported: true, token: "t",
        onDone: async () => null, busyAny: false, onBusyChange: () => {{}}, compact: true, showTechnical: false }});
      const okNodes = walk(okTree).filter((n) => String(n.props?.class || "").includes("message ok"));

      // 6) ToolCard keeps ConsoleOutcome visible when ConsoleStep unmounts after becoming ready.
      const readyItem = model.buildAppsView({{ connections: [
        {{ id: "codex_cli", kind: "executor", installed: true, session: "signed_in", enabled: true, available: true }},
      ] }}, null, "simple", {{ executors: [{{ id: "codex_cli", state: "active" }}] }}).executors[0];
      globalThis.__states = [false, null, false, [], {{ ranStep: "login", result: {{ state: "closed", console_exit_code: 3221225786,
        recheckRow: {{ id: "codex_cli", installed: true, session: "signed_in", available: true }} }} }}];
      globalThis.__hook = 0; globalThis.__set = [];
      const readyCard = mod.ToolCard({{ item: readyItem, composerOptions: null, allowLaunch: true, consoleSupported: true, token: "t",
        onRowUpdated: () => {{}}, onActivationChanged: () => {{}}, busyAny: false, onBusyChange: () => {{}}, mode: "simple" }});
      const cardOkNodes = walk(readyCard).filter((n) => String(n.props?.class || "").includes("message ok"));
      const cardDetails = walk(readyCard).filter((n) => n.type === "details" && String(n.props?.class || "").includes("apps-tech-details"));

      console.log(JSON.stringify({{
        openButtons: openButtons.length,
        openText,
        busyDisabled: Boolean(busyBtn?.props?.disabled),
        busyBtnText: textOf(busyBtn),
        posts: globalThis.__posts,
        failedOkCount: failedOk.length,
        failedMainText,
        failedDetailsCount: failedDetails.length,
        failedSummary: textOf(failedSummary),
        failedDetailsText: textOf(failedDetails[0]),
        okCount: okNodes.length,
        okText: textOf(okNodes[0]),
        cardOkCount: cardOkNodes.length,
        cardOkText: textOf(cardOkNodes[0]),
        cardDetailsText: textOf(cardDetails[0]),
      }}));
    """, language=lang)

    assert result["openButtons"] == 0
    assert result["busyDisabled"] is True
    assert result["posts"] == [{"path": "/gui/api/setup/console", "body": {"id": "codex_cli", "step": "install", "language": lang}}]
    assert result["failedOkCount"] == 0
    assert result["failedDetailsCount"] == 1
    assert "3221225786" not in result["failedMainText"]
    assert "exit code" not in result["failedMainText"].lower()
    assert "3221225786" in result["failedDetailsText"]
    assert result["okCount"] == 1
    assert "3221225786" not in result["okText"]
    assert "exit code" not in result["okText"].lower()
    assert result["cardOkCount"] == 1
    assert "3221225786" not in result["cardOkText"]
    assert "3221225786" in result["cardDetailsText"]
    if lang == "es":
        assert "Termina en la ventana que se abrió. Al cerrarla, comprobaremos solos." in result["openText"]
        assert "Hazlo por mí" not in result["busyBtnText"]
        assert "Termina en la ventana abierta" in result["busyBtnText"]
        assert result["failedSummary"] == "Detalles"
        assert "Código de salida: 3221225786" in result["failedDetailsText"]
    else:
        assert "Finish in the window that opened. When you close it, we will check automatically." in result["openText"]
        assert "Do it for me" not in result["busyBtnText"]
        assert "Finish in the open window" in result["busyBtnText"]
        assert result["failedSummary"] == "Details"
        assert "Exit code: 3221225786" in result["failedDetailsText"]


@needs_node
def test_apps_i18n_help_and_index_have_no_exit_code_outside_details():
    dicts = _node(f"""
      import apps from {json.dumps((APPS / "i18n.js").as_uri())};
      import {{ HELP }} from {json.dumps((APPS / "help.js").as_uri())};
      console.log(JSON.stringify({{ en: apps.en, es: apps.es, help: HELP }}));
    """)
    for lang in ("en", "es"):
        for key, value in dicts[lang].items():
            if not isinstance(value, str):
                continue
            if key in {"ext.apps.console.exit_code_detail", "ext.apps.console.exit_code_missing"}:
                continue
            assert "exit code" not in value.lower(), (lang, key, value)
            assert "código de salida" not in value.lower(), (lang, key, value)
    assert "Console open" not in " ".join(dicts["help"]["apps.open_console"]["more"])
    assert "Consola abierta" not in " ".join(dicts["es"]["help.apps.open_console"]["more"])
    index_src = (APPS / "index.js").read_text(encoding="utf-8")
    assert "console_exit_code ?? 0" not in index_src
    assert "innerHTML" not in index_src and "style=" not in index_src
