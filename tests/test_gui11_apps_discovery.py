# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T05: the card «Search for apps on this computer» of «Apps y agentes» and the rows that say «Not searched yet».
EXA-T17: «Choose file…» on the five CLI cards, saved per installation in ``<local_dir>/cli-rutas.json`` after ``--version``.

The pure models run in Node (skipped without it); the components are read as source. The server routes run in a test client
with a double of the native file dialog and of the ``--version`` answer: no real dialog opens and no real program starts."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.executors import process
from multiagent.gui import STATIC_DIR, desktop_picker
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from multiagent.services import project_folders as project_folders_module

APPS = STATIC_DIR / "extensions" / "apps"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def navigator(language: str) -> list[str]:
    return ["--import", f"data:text/javascript,Object.defineProperty(globalThis,'navigator',{{value:{{language:'{language}'}},configurable:true}})"]


def node(body: str, language: str = "en-US"):
    imports = "\n".join([
        f"import * as discovery from {json.dumps((APPS / 'discovery-model.js').as_uri())};",
        f"import * as model from {json.dumps((APPS / 'model.js').as_uri())};",
        f"import * as start from {json.dumps((STATIC_DIR / 'js' / 'start-model.js').as_uri())};",
        f"import dictionaries from {json.dumps((APPS / 'i18n.js').as_uri())};",
    ])
    result = subprocess.run([NODE, *navigator(language), "--input-type=module", "-e", imports + "\n" + body], capture_output=True,
                            text=True, encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


PRESETS = [
    {"app": "claude", "id": "claude_cli", "install": {"command": ["winget", "install", "Anthropic.ClaudeCode"], "source": "https://example.test/claude", "source_date": "2026-11-19"}},
    {"app": "codex", "id": "codex_cli", "install": {"command": ["npm", "install", "-g", "@openai/codex"], "source": "https://example.test/codex", "source_date": "2026-11-19"}},
    {"app": "copilot", "id": "copilot_cli", "install": {"command": ["winget", "install", "GitHub.Copilot"], "source": "https://example.test/copilot", "source_date": "2026-11-19"}},
    {"app": "agy", "id": "antigravity_cli", "install": None},
]
READS = {"claude": [["--version"], ["auth", "status"]], "codex": [["--version"], ["login", "status"], ["app-server"]],
         "copilot": [["--version"], ["--headless", "--stdio"]], "agy": [["--version"], ["models"]]}      # MOD-T10: also the models


def discovery(**fields):
    base = {"answer": None, "at": None, "by": None, "allowed": False, "releases": ["version", "session_state"],
            "not_released": ["install", "sign_in", "activate", "credentials", "quota"], "reads": READS,
            "stored_in": "gui-settings.json", "presets": PRESETS}
    return {**base, **fields}


def unsearched_row(identifier, **fields):
    base = {"id": identifier, "kind": "executor", "installed": None, "version": None, "session": "unknown", "enabled": False,
            "available": False, "reason": "consent_required", "missing_step": None, "discovery": "consent_required"}
    return {**base, **fields}


# --- the card, in both modes -----------------------------------------------------------------------------------------------

@needs_node
def test_before_the_answer_the_card_offers_search_once_and_not_now():
    view = node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(discovery())}, 'simple')));")
    assert view["state"] == "unanswered" and view["title"] == "Search for apps on this computer"
    assert [button["label"] for button in view["buttons"]] == ["Search once", "Not now"]
    assert [button["answer"] for button in view["buttons"]] == ["accepted", "declined"]
    assert "which apps are installed, their version, whether they are signed in and which models they offer" in view["summary"]      # MOD-T10
    assert "only" not in view["summary"]


@needs_node
def test_simple_mode_says_it_in_one_sentence_and_shows_no_command():
    view = node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(discovery(answer='accepted', at='2026-11-26T20:00:00+00:00'))}, 'simple')));")
    assert view["lines"] == [] and view["presetsTitle"] is None
    assert all(preset["command"] is None for preset in view["presets"])
    assert "winget" not in json.dumps(view) and "npm" not in json.dumps(view)


@needs_node
def test_advanced_mode_adds_the_read_commands_and_where_the_answer_is_saved():
    view = node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(discovery())}, 'advanced')));")
    reads = next(line for line in view["lines"] if line["kind"] == "reads")["commands"]
    assert reads == ["claude --version", "claude auth status", "codex --version", "codex login status", "codex app-server",
                     "copilot --version", "copilot --headless --stdio", "agy --version", "agy models"]
    stored = next(line for line in view["lines"] if line["kind"] == "stored")["text"]
    assert "gui-settings.json" in stored and "measured again after a restart" in stored


@needs_node
def test_the_fixed_note_says_what_the_consent_does_not_release_in_every_state():
    for answer in (None, "accepted", "declined"):
        view = node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(discovery(answer=answer))}, 'simple')));")
        assert view["note"] == "This does not install apps, sign in, activate any app, read credentials or spend quota."


@needs_node
def test_after_accepting_the_card_can_withdraw_and_after_declining_it_can_search_again():
    accepted = node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(discovery(answer='accepted'))}, 'advanced')));")
    assert [button["label"] for button in accepted["buttons"]] == ["Withdraw consent"] and accepted["buttons"][0]["answer"] == "declined"
    declined = node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(discovery(answer='declined'))}, 'advanced')));")
    assert [button["label"] for button in declined["buttons"]] == ["Search once"]
    assert declined["summary"].startswith("Nothing is searched")


@needs_node
def test_the_presets_list_the_official_commands_and_agy_has_no_install():
    view = node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(discovery(answer='accepted'))}, 'advanced')));")
    presets = {preset["app"]: preset for preset in view["presets"]}
    assert presets["codex"]["command"] == "npm install -g @openai/codex" and presets["codex"]["source"] == "https://example.test/codex"
    assert presets["codex"]["sourceDate"] == "2026-11-19" and presets["claude"]["command"] == "winget install Anthropic.ClaudeCode"
    assert presets["agy"]["installable"] is False and presets["agy"]["command"] is None and "no install command" in presets["agy"]["text"]


@needs_node
def test_the_answer_body_carries_the_answer_and_a_yes_asks_for_no_wait():
    bodies = node("console.log(JSON.stringify([discovery.answerBody('accepted'), discovery.answerBody('declined'), discovery.answerBody('anything else')]));")
    assert bodies == [{"answer": "accepted", "measure": False}, {"answer": "declined"}, {"answer": "declined"}]


# --- the rows before the answer --------------------------------------------------------------------------------------------

@needs_node
def test_an_unsearched_card_says_not_searched_yet_and_offers_no_step():
    built = node(f"""
      const view = model.buildAppsView({{ connections: [{json.dumps(unsearched_row('claude_cli'))}] }}, null, "advanced", {{ executors: [{{ id: "claude_cli", state: "not_installed", consent_required: true, session: "unknown", paused: null, changes: [] }}] }});
      const item = view.executors[0];
      console.log(JSON.stringify({{ chip: item.chip, installed: item.installed, version: item.version, session: item.session, action: item.action,
        activation: item.activation, reason: item.reasonText, line: item.missingLine, open: item.defaultOpen }}));
    """)
    assert built["chip"] == {"status": "unsearched", "label": "Not searched yet"}
    assert built["installed"] == built["version"] == built["session"] == "Not searched yet"
    assert built["action"] is None and built["activation"] is None and built["reason"] is None and built["line"] is None
    assert built["open"] is False


@needs_node
def test_an_activated_executor_keeps_its_active_chip_without_a_search():
    built = node(f"""
      const row = {json.dumps(unsearched_row('claude_cli', reason=None, available=True, enabled=True))};
      const view = model.buildAppsView({{ connections: [row] }}, null, "advanced", {{ executors: [{{ id: "claude_cli", state: "active", session: "unknown", paused: null, changes: [], activated_at: "2026-11-20T10:00:00+00:00" }}] }});
      const item = view.executors[0];
      console.log(JSON.stringify({{ chip: item.chip.status, installed: item.installed, activation: item.activation && item.activation.state }}));
    """)
    assert built == {"chip": "active", "installed": "Not searched yet", "activation": "active"}


@needs_node
def test_after_the_search_the_cards_are_the_ones_of_today():
    built = node(f"""
      const rows = [{{ id: "codex_cli", kind: "executor", installed: false, available: false, reason: "not_installed", missing_step: "install", enabled: false, session: "unknown" }}];
      const view = model.buildAppsView({{ connections: rows }}, {{ plans: {{ codex_cli: {{ install: {{ command: ["npm", "install", "-g", "@openai/codex"], source: "https://example.test/codex", source_date: "2026-11-19" }} }} }} }}, "advanced", null);
      const item = view.executors[0];
      console.log(JSON.stringify({{ chip: item.chip.status, installed: item.installed, kind: item.action.kind, step: item.action.step, command: item.action.commandText }}));
    """)
    assert built == {"chip": "waiting", "installed": "No", "kind": "console", "step": "install", "command": "npm install -g @openai/codex"}


# --- «Inicio» only points at the card --------------------------------------------------------------------------------------

@needs_node
def test_home_says_apps_were_not_searched_and_never_asks_for_a_search_itself():
    rows = node("""
      const steps = [{ id: "connect", title: "Connect an app", done: false, applicable: true },
                     { id: "activate", title: "Activate it", done: false, applicable: false }];
      const none = start.startRows({ steps, pending: ["connect"], discovery: null });
      const accepted = start.startRows({ steps, pending: ["connect"], discovery: "accepted" });
      const old = start.startRows({ steps, pending: ["connect"] });
      console.log(JSON.stringify({ none, accepted, old }));
    """)
    note = "Apps have not been searched for yet. Open Apps & models and choose “Search once”."
    assert [row["note"] for row in rows["none"]] == [note, note]
    assert rows["none"][0]["actions"] == [{"kind": "link", "label": "Connect an app", "href": "#apps"}]
    assert [row.get("note") for row in rows["accepted"]] == [None, "Not applicable: no app that can do jobs was detected on this computer."]
    assert [row.get("note") for row in rows["old"]] == [None, "Not applicable: no app that can do jobs was detected on this computer."]


def test_home_and_the_apps_screen_start_nothing_and_only_a_press_writes_the_answer():
    start = (STATIC_DIR / "js" / "start.js").read_text(encoding="utf-8")
    assert "connections" not in start and "discovery" not in start        # «Inicio» does not call or write it
    index = (APPS / "index.js").read_text(encoding="utf-8")
    card = (APPS / "discovery.js").read_text(encoding="utf-8")
    assert "apiPut(DISCOVERY_PATH" in card and card.count("onClick=${() => send(") == 3
    assert card.count("apiPut(") == 1 and "useEffect" not in card          # nothing writes it on its own
    assert 'apiGet(DISCOVERY_PATH' in index
    writes = index.replace("apiPut } from", "")
    assert writes.count("apiPut(") == 2                                    # the key form and, since UX-T28, who prepares the drafts
    assert 'apiPut(`/gui/api/connections/${item.id}/key`, token, body)' in writes
    assert "apiPut(DRAFT_MODEL_PATH, token, change)" in writes             # UX-T37: the model, the app left marked or both, in one write
    assert index.split("function DraftModelSection(")[1].split("\nexport function ")[0].count("onClick=${() => choose(") == 3     # only a press writes
    assert "apiPost(\"/gui/api/connections" not in index.split("function ToolCard")[0]     # no probe runs on opening the screen


# --- every install asks for its own confirmation ---------------------------------------------------------------------------

def test_each_install_has_its_own_confirmation_and_then_a_separate_sign_in_step():
    index = (APPS / "index.js").read_text(encoding="utf-8")
    console_step = index[index.index("function ConsoleStep"):index.index("function MissingStep")]
    assert 'setPhase("confirm")' in console_step and "data-help-exempt=\"confirm\" disabled=${phase === \"running\"} onClick=${launch}" in console_step
    assert 'apiPost("/gui/api/setup/console"' in console_step and console_step.count("apiPost(") == 1
    assert 't("ext.apps.do_it_for_me")' in console_step
    assert 't("ext.apps.install.sign_in_yourself")' in console_step
    assert "DISCOVERY_PATH" not in console_step                              # the search answer never stands for an install
    assert "showSignInAfterConsole(ranStep, result)" in console_step         # the line follows the launched step and the exit code
    assert "setRanStep(action.step)" in console_step.split("async function launch()")[1].split("try {")[0]
    assert "result && action.step" not in console_step


@needs_node
def test_the_sign_in_line_follows_the_launched_step_and_the_exit_code():
    cases = node('''console.log(JSON.stringify([
        model.showSignInAfterConsole("install", { console_exit_code: 0 }),
        model.showSignInAfterConsole("install", { console_exit_code: 0, recheck: { step: "login" } }),
        model.showSignInAfterConsole("install", { console_exit_code: 1 }),
        model.showSignInAfterConsole("login", { console_exit_code: 0 }),
        model.showSignInAfterConsole("install", null),
        model.showSignInAfterConsole(null, { console_exit_code: 0 }),
    ]))''')
    assert cases == [True, True, False, False, False, False]


def test_search_once_does_not_read_everything_again():
    index = (APPS / "index.js").read_text(encoding="utf-8")
    assert "onAnswered=${loadAll}" not in index and "onAnswered=${handleAnswered}" in index
    handler = index[index.index("async function handleAnswered"):index.index("function handleRowUpdated")]
    assert "saved.discovery" in handler and "saved.connections" in handler
    assert '"/gui/api/connections"' not in handler
    # UX-T23: only rows that came without a measurement are checked, once, by the usual load
    assert handler.count("loadAll()") == 1 and "row?.measured === false" in handler[:handler.index("loadAll()")]
    for path in ("/gui/api/executors/activations", "/gui/api/setup/status", "/gui/api/composer/options"):
        assert f'apiGet("{path}"' in handler


# --- what stays --------------------------------------------------------------------------------------------------------------

def test_the_controls_of_today_are_still_there():
    index = (APPS / "index.js").read_text(encoding="utf-8")
    for key in ("ext.apps.refresh", "ext.apps.recheck", "ext.apps.activation.stop_all.button", "ext.apps.do_it_for_me",
                "ext.apps.activation.activate", "ext.apps.probe"):
        assert key in index, key
    assert 'href="#concurrency"' in index and "<${ActivationPanel}" in index and "<${AcpPanel}" in index and "<${StopAll}" in index


# --- texts in both languages ------------------------------------------------------------------------------------------------

@needs_node
def test_every_new_text_exists_in_english_and_spanish():
    dictionaries = node("console.log(JSON.stringify({ en: Object.keys(dictionaries.en), es: Object.keys(dictionaries.es) }));")
    new = [key for key in dictionaries["en"] if key.startswith("ext.apps.discovery.")] + [
        "ext.apps.chip.unsearched", "ext.apps.reason.consent_required", "ext.apps.install.button", "ext.apps.install.sign_in_yourself"]
    assert len([key for key in new if key.startswith("ext.apps.discovery.")]) >= 20
    for key in new:
        assert key in dictionaries["es"], key
    help_source = (APPS / "help.js").read_text(encoding="utf-8")
    for topic in ("apps.discovery", "apps.discovery_accept", "apps.discovery_decline", "apps.discovery_withdraw"):
        assert f'"{topic}"' in help_source and f"help.{topic}" in dictionaries["es"], topic


@needs_node
def test_the_spanish_card_and_the_home_note_read_in_spanish():
    view = node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(discovery())}, 'simple')));", language="es-ES")
    assert view["title"] == "Buscar apps en este equipo" and [button["label"] for button in view["buttons"]] == ["Buscar una vez", "Ahora no"]
    assert view["note"] == "Esto no instala apps, no inicia sesión, no activa ninguna app, no lee credenciales y no gasta cuota."
    rows = node("""
      console.log(JSON.stringify(start.startRows({ steps: [{ id: "connect", title: "Conectar", done: false, applicable: true }], pending: ["connect"], discovery: null })));
    """, language="es-ES")
    assert rows[0]["note"] == "Aún no se han buscado las apps. Abre «Apps y modelos» y elige «Buscar una vez»."
    built = node(f"""
      const view = model.buildAppsView({{ connections: [{json.dumps(unsearched_row('codex_cli'))}] }}, null, "simple");
      const card = view.executors[0];
      console.log(JSON.stringify({{ chip: card.chip, state: card.simpleState, step: card.simpleStep }}));
    """, language="es-ES")
    # Nothing was measured, so the closed card names no missing step either.
    assert built == {"chip": {"status": "unsearched", "label": "Sin buscar aún"}, "state": "Sin buscar aún", "step": ""}


def test_no_text_of_the_card_is_injected_as_html_and_no_style_leaves_the_apps_prefix():
    card = (APPS / "discovery.js").read_text(encoding="utf-8")
    assert "innerHTML" not in card and "dangerouslySetInnerHTML" not in card
    css = (APPS / "style.css").read_text(encoding="utf-8")
    block = css[css.index("EXA-T05"):css.index("ACP-T04: the Codex ACP card")]
    assert re.findall(r"^([.#][\w-]+)", block, re.M) and all(name.startswith(".apps-") for name in re.findall(r"^(\.[\w-]+)", block, re.M))


# === EXA-T17: «Choose file…» per installation ==============================================================================

CLI_IDS = ("claude_cli", "codex_cli", "copilot_cli", "antigravity_cli", "codex_acp")
PROGRAMS = {"claude_cli": "claude", "codex_cli": "codex", "copilot_cli": "copilot", "antigravity_cli": "agy",
            "codex_acp": "codex-acp"}


def fake_cli(folder: Path, name: str) -> Path:
    """An empty file with a CLI's name, executable for the platform; nothing ever runs it (``process.run`` is a double)."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"")
    path.chmod(0o755)
    return path


def program_file(name: str, *, shim: bool = False) -> str:
    """The file name a CLI has on this platform: ``name.exe`` (or the ``name.cmd`` shim) on Windows, the bare name
    elsewhere (where ``connections.program_file_names`` accepts only that one)."""
    if sys.platform != "win32":
        return name
    return name + (".cmd" if shim else ".exe")


def answer_version(monkeypatch, text: str = "2.1.0", *, exit_code: int = 0) -> list:
    """``process.run`` answers ``--version`` like a CLI would; it records every argv and starts nothing."""
    calls: list = []

    def run(argv, **kwargs):
        calls.append(list(argv))
        return SimpleNamespace(exit_code=exit_code, stdout_tail=text, stderr_tail="", timed_out=False, cancelled=False,
                               stdout_truncated=False, stderr_truncated=False)

    monkeypatch.setattr(process, "run", run)
    return calls


def cli_settings(root: Path) -> Settings:
    return Settings(_env_file=None, local_dir=root / "local", worker_enabled=False, mock_mode=True, gemini_api_key="",
                    openai_api_key="", openai_enabled=False, gui_token_file=root / "token" / "gui-token")


@pytest.fixture
def server(tmp_path, monkeypatch):
    settings = cli_settings(tmp_path)
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    app = create_app(services=services)
    dialog = {"answer": None, "calls": []}

    def file_picker(**kwargs):
        dialog["calls"].append(kwargs)
        return dialog["answer"]

    app.state.file_picker = file_picker
    monkeypatch.setattr(desktop_picker, "file_picker", file_picker, raising=False)    # the real dialog is never reached
    with TestClient(app, base_url="http://localhost") as client:
        yield SimpleNamespace(tmp=tmp_path, settings=settings, services=services, app=app, client=client, dialog=dialog,
                              auth={"Authorization": f"Bearer {token}"})
    services.runs.close()


def saved(env) -> dict:
    path = env.settings.local_dir / "cli-rutas.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def pick(env, connection_id: str, body=None):
    return env.client.post(f"/gui/api/connections/{connection_id}/executable/pick", headers=env.auth,
                           json={} if body is None else body)


def reason(response) -> str | None:
    return (response.json().get("detail") or {}).get("details", {}).get("reason")


def test_a_chosen_program_is_checked_with_version_and_saved_for_this_installation_only(server, tmp_path, monkeypatch):
    program = fake_cli(tmp_path / "tools", program_file("claude"))
    server.dialog["answer"] = str(program)
    calls = answer_version(monkeypatch, "claude 2.1.0 (Claude Code)")
    answer = pick(server, "claude_cli")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["cancelled"] is False and body["executable"]["version"] == "2.1.0"
    assert Path(body["executable"]["path"]) == program and body["connection"]["chosen_executable"]["version"] == "2.1.0"
    assert calls == [[str(program), "--version"]]                     # the only command: «--version» of the chosen file
    entry = saved(server)["paths"]["claude_cli"]
    assert Path(entry["path"]) == program and entry["version"] == "2.1.0" and entry["by"] == "user:gui"
    assert server.services.connections.configured_paths() == {"claude": entry["path"]}
    assert server.dialog["calls"] and program_file("claude") in json.dumps(server.dialog["calls"][0].get("filters"))
    # another installation (another LOCAL_DIR) knows nothing of it
    other = ApplicationServices.create(cli_settings(tmp_path / "other"), dry_run=True)
    try:
        assert other.connections.configured_paths() == {}
        assert not (other.settings.local_dir / "cli-rutas.json").exists()
    finally:
        other.runs.close()


def test_a_failed_version_check_saves_nothing_and_keeps_the_previous_choice(server, tmp_path, monkeypatch):
    first = fake_cli(tmp_path / "tools", program_file("codex"))
    server.dialog["answer"] = str(first)
    answer_version(monkeypatch, "codex-cli 0.9.1")
    assert pick(server, "codex_cli").status_code == 200
    before = saved(server)
    server.dialog["answer"] = str(fake_cli(tmp_path / "elsewhere", program_file("codex", shim=True)))
    for text, exit_code in (("codex-cli 0.9.2", 1), ("no version here", 0)):
        answer_version(monkeypatch, text, exit_code=exit_code)
        refused = pick(server, "codex_cli")
        assert refused.status_code == 422, refused.text
        assert reason(refused) == "version_check_failed"
        assert saved(server) == before                                  # nothing written, the first choice stays


@pytest.mark.parametrize("case", ["working_folder", "sibling_worktree", "other_cli"])
def test_a_copy_in_the_working_folder_a_worktree_or_with_another_cli_name_is_refused(server, tmp_path, monkeypatch, case):
    calls = answer_version(monkeypatch)
    if case == "working_folder":
        work = tmp_path / "work"
        program = fake_cli(work / "bin", program_file("claude"))
        monkeypatch.chdir(work)
        expected = "executable_in_forbidden_folder"
    elif case == "sibling_worktree":
        main = tmp_path / "main"
        (main / ".git" / "worktrees" / "wt1").mkdir(parents=True)
        (main / ".git" / "worktrees" / "wt1" / "gitdir").write_text(str(tmp_path / "wt1" / ".git"), encoding="utf-8")
        monkeypatch.setattr(project_folders_module, "_framework_checkout", lambda: main)
        program = fake_cli(tmp_path / "wt1" / "bin", program_file("claude"))
        expected = "executable_in_forbidden_folder"
    else:
        program = fake_cli(tmp_path / "tools", program_file("codex"))
        expected = "executable_name_mismatch"
    server.dialog["answer"] = str(program)
    refused = pick(server, "claude_cli")
    assert refused.status_code == 422, refused.text
    assert reason(refused) == expected
    assert calls == [] and saved(server) == {}                         # refused before anything starts or is written


def test_the_routes_need_the_gui_token_and_take_no_path_in_the_body(server, tmp_path, monkeypatch):
    server.dialog["answer"] = str(fake_cli(tmp_path / "tools", program_file("claude")))
    calls = answer_version(monkeypatch)
    for action in ("pick", "clear"):
        anonymous = server.client.post(f"/gui/api/connections/claude_cli/executable/{action}", json={})
        assert anonymous.status_code == 401, (action, anonymous.status_code)
    for body in ({"path": str(tmp_path / "tools" / "claude.exe")}, {"actor": "user:gui"}, {"executable": "claude"}):
        refused = pick(server, "claude_cli", body)
        assert refused.status_code == 422, refused.text
        assert any(error.get("type") == "extra_forbidden" for error in refused.json()["detail"]["details"]["errors"])
    assert server.dialog["calls"] == [] and calls == [] and saved(server) == {}
    assert server.client.post("/api/v1/connections/claude_cli/executable/pick", headers=server.auth, json={}).status_code in (404, 405)


def test_clear_forgets_the_choice_and_detection_goes_back_to_the_known_places(server, tmp_path, monkeypatch):
    server.dialog["answer"] = str(fake_cli(tmp_path / "tools", program_file("copilot", shim=True)))
    answer_version(monkeypatch, "GitHub Copilot CLI 0.0.354")
    assert pick(server, "copilot_cli").status_code == 200
    assert "copilot_cli" in saved(server)["paths"]
    cleared = server.client.post("/gui/api/connections/copilot_cli/executable/clear", headers=server.auth, json={})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["cleared"] is True and cleared.json()["connection"]["chosen_executable"] is None
    assert saved(server)["paths"] == {} and server.services.connections.configured_paths() == {}
    again = server.client.post("/gui/api/connections/copilot_cli/executable/clear", headers=server.auth, json={})
    assert again.status_code == 200 and again.json()["cleared"] is False


def test_cancel_saves_nothing_and_an_unknown_or_model_connection_is_not_found(server, monkeypatch):
    calls = answer_version(monkeypatch)
    server.dialog["answer"] = None
    cancelled = pick(server, "antigravity_cli")
    assert cancelled.status_code == 200 and cancelled.json()["cancelled"] is True
    for identifier in ("gemini", "nothing"):
        assert pick(server, identifier).status_code == 404
    assert calls == [] and saved(server) == {}


def test_one_dialog_at_a_time(server, tmp_path):
    server.dialog["answer"] = str(fake_cli(tmp_path / "tools", program_file("claude")))
    assert desktop_picker._DIALOG_LOCK.acquire(blocking=False)
    try:
        busy = pick(server, "claude_cli")
    finally:
        desktop_picker._DIALOG_LOCK.release()
    assert busy.status_code == 409 and reason(busy) == "dialog_already_open"
    assert server.dialog["calls"] == [] and saved(server) == {}


def test_codex_acp_is_checked_with_version_too_and_resolves_to_the_chosen_copy(server, tmp_path, monkeypatch):
    program = fake_cli(tmp_path / "tools", program_file("codex-acp"))
    server.dialog["answer"] = str(program)
    calls = answer_version(monkeypatch, "codex-acp 2.12.0")
    answer = pick(server, "codex_acp")
    assert answer.status_code == 200, answer.text
    assert calls == [[str(program), "--version"]]
    assert Path(server.services.connections._acp_resolver(Path.cwd())) == program
    assert answer.json()["connection"]["installed"] is True


@pytest.mark.parametrize("connection_id", CLI_IDS)
def test_each_of_the_five_clis_takes_only_its_own_program(server, tmp_path, monkeypatch, connection_id):
    answer_version(monkeypatch, "9.9.9")
    program = fake_cli(tmp_path / connection_id, program_file(PROGRAMS[connection_id]))
    server.dialog["answer"] = str(program)
    assert pick(server, connection_id).status_code == 200
    assert Path(saved(server)["paths"][connection_id]["path"]) == program


def test_the_file_dialog_is_the_folder_dialog_without_folders_and_shares_its_lock(monkeypatch):
    """The real COM dialog is never opened: only the call into it, its options and its filter are checked."""
    seen = []
    monkeypatch.setattr(desktop_picker, "_is_interactive_desktop", lambda: True)
    monkeypatch.setattr(desktop_picker, "_open_windows_file_dialog",
                        lambda title, filters=(): seen.append((title, list(filters))) or r"C:\Tools\claude.exe")
    chosen = desktop_picker.pick_file(title="Choose the claude program", filters=[("claude", "claude.exe;claude.cmd")])
    assert chosen == r"C:\Tools\claude.exe" and seen == [("Choose the claude program", [("claude", "claude.exe;claude.cmd")])]
    assert desktop_picker.file_dialog_options(0) & desktop_picker.FOS_PICKFOLDERS == 0
    assert desktop_picker.file_dialog_options(0) & desktop_picker.FOS_FILEMUSTEXIST
    monkeypatch.setattr(desktop_picker, "_is_interactive_desktop", lambda: False)
    with pytest.raises(Exception) as headless:
        desktop_picker.pick_file()
    assert headless.value.details["reason"] == "desktop_dialog_unavailable"


# --- the five CLI cards ------------------------------------------------------------------------------------------------------

def executor_row(identifier, **fields):
    base = {"id": identifier, "kind": "executor", "installed": True, "version": "1.0.0", "session": "signed_in", "enabled": False,
            "available": False, "reason": "disabled", "missing_step": "enable", "chosen_executable": None}
    return {**base, **fields}


@needs_node
def test_every_cli_card_offers_choose_file_and_remove_only_when_a_file_was_chosen():
    rows = [executor_row(identifier) for identifier in CLI_IDS]
    rows[0]["chosen_executable"] = {"path": "D:\\Tools\\claude.exe", "version": "2.1.0", "at": "2026-12-07T20:00:00+00:00"}
    built = node(f"""
      const view = model.buildAppsView({{ connections: {json.dumps(rows)} }}, null, "simple", null);
      console.log(JSON.stringify(view.executors.map((item) => [item.id, item.executable])));
    """)
    assert [identifier for identifier, _ in built] == ["claude_cli", "codex_cli", "codex_acp", "copilot_cli", "antigravity_cli"]
    for identifier, executable in built:
        assert executable["buttons"][0] == {"id": "choose", "label": "Choose file…"}, identifier
    claude = dict(built)["claude_cli"]
    assert [button["label"] for button in claude["buttons"]] == ["Choose file…", "Remove chosen path"]
    assert claude["line"] == "Program you chose: D:\\Tools\\claude.exe (version 2.1.0)"
    assert [button["label"] for button in dict(built)["codex_cli"]["buttons"]] == ["Choose file…"]
    assert "usual places" in dict(built)["codex_cli"]["line"]
    models = node("""
      const view = model.buildAppsView({ connections: [{ id: "gemini", kind: "model", available: true }] }, null, "simple", null);
      console.log(JSON.stringify(view.models.map((item) => item.executable || null)));
    """)
    assert models == [None]


@needs_node
def test_a_failed_version_check_and_the_other_refusals_read_in_plain_words_in_both_languages():
    script = """
      const failure = (reason, details = {}) => ({ code: "invalid_request", details: { reason, ...details } });
      console.log(JSON.stringify([
        model.executableErrorText(failure("version_check_failed"), "Claude Code"),
        model.executableErrorText(failure("executable_name_mismatch", { expected: ["claude.exe", "claude.cmd"] }), "Claude Code"),
        model.executableErrorText(failure("executable_in_forbidden_folder"), "Claude Code"),
        model.executableErrorText(failure("dialog_already_open"), "Claude Code"),
        model.executableErrorText(failure("something_new"), "Claude Code"),
        model.executableOutcome({ cancelled: true }, "Claude Code"),
        model.executableOutcome({ cancelled: false, executable: { version: "2.1.0" }, activation_paused: true }, "Claude Code"),
      ]));
    """
    english = node(script)
    assert english[0] == "Claude Code did not answer “--version” with that file, so nothing was saved. Choose the program of Claude Code."
    assert english[1] == "That file is not Claude Code. Choose the one named claude.exe or claude.cmd."
    assert "worktree" in english[2] and english[4] is None
    assert english[5] == {"ok": True, "text": "No file was chosen; nothing changed."}
    assert english[6]["ok"] is True and "2.1.0" in english[6]["text"] and "activate it again" in english[6]["text"]
    spanish = node(script, language="es-ES")
    assert spanish[0] == "Claude Code no respondió a «--version» con ese archivo, así que no se guardó nada. Elige el programa de Claude Code."
    assert spanish[1] == "Ese archivo no es Claude Code. Elige el que se llama claude.exe o claude.cmd."
    assert spanish[5] == {"ok": True, "text": "No se eligió ningún archivo; no cambió nada."}
    assert all(text not in json.dumps(spanish) for text in ("version_check_failed", "executable_", "dialog_already_open"))


@needs_node
def test_the_search_card_names_the_five_clis_and_never_promises_the_whole_disk():
    for mode, english, spanish_names in (     # USO-T19: simple mode names the apps, not their commands
            ("simple", "Claude, Codex, Copilot, Antigravity and the Codex live adapter", "Claude, Codex, Copilot, Antigravity y el adaptador de Codex en vivo"),
            ("advanced", "Claude, Codex, Copilot, agy and codex-acp", "Claude, Codex, Copilot, agy y codex-acp")):
        view = node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(discovery())}, '{mode}')));")
        assert english in view["scope"], mode
        assert "never across the whole disk" in view["scope"] and "Choose file…" in view["scope"], mode
        spanish = node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(discovery())}, '{mode}')));", language="es-ES")
        assert spanish_names in spanish["scope"] and "nunca en todo el disco" in spanish["scope"], mode
    advanced = node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(discovery())}, 'advanced')));")
    assert "PATH" in advanced["scope"] and "~/.local/bin" in advanced["scope"]
    card = (APPS / "discovery.js").read_text(encoding="utf-8")
    assert "${view.scope}" in card


@needs_node
def test_search_permission_says_it_reads_models_without_using_quota_in_both_languages():
    for language, phrase in (("en-US", "which models they offer, without using quota"),
                             ("es-ES", "qué modelos ofrecen, sin gastar cuota")):
        for mode in ("simple", "advanced"):
            view = node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(discovery())}, {json.dumps(mode)})));",
                        language=language)
            assert phrase in view["scope"]


def component_module(tmp_path):
    """index.js with its imports replaced by small doubles, so its components render in Node without a DOM."""
    source = (APPS / "index.js").read_text(encoding="utf-8")
    source = re.sub(r"^import .*?;[^\r\n]*\r?\n", "", source, flags=re.M)
    source = source.replace("export function AppsView(", "function AppsView(")
    prefix = f"""
import {{ html }} from {json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())};
import {{ currentLanguage, t }} from {json.dumps((STATIC_DIR / "js" / "i18n.js").as_uri())};
import {{ buildAppsView, canShowAllReady, consoleOutcome, defaultModelEffort, effortCheckModels, groupModelsByType, executableErrorText, executableOutcome }} from {json.dumps((APPS / "model.js").as_uri())};
const useState = (initial) => {{
  const value = globalThis.__states[globalThis.__hook++];
  return [value === undefined ? initial : value, (next) => globalThis.__set.push(next)];
}};
const useEffect = () => {{}};
const useRef = (initial) => ({{ current: initial }});
class ApiError extends Error {{ constructor(fields) {{ super(fields.message || ""); Object.assign(this, fields); }} }}
const apiGet = async () => ({{}});
const apiPost = async (path, token, body) => {{ globalThis.__posts.push({{ path, body }}); if (globalThis.__fail) throw new ApiError(globalThis.__fail); return globalThis.__answer; }};
const registerHelp = () => {{}};
const registerView = () => {{}};
const currentMode = () => "simple";
const Help = () => null;
const helpFor = (topic) => ({{ "data-topic": topic }});
const errorText = (error) => "raw:" + String(error && error.code);
const fmtDate = (value) => value;
const StatusChip = () => null;
const Tabs = () => null;
const HELP = {{}};
const activationNote = () => ({{}});
const stopAllConfirmText = () => "";
const AgentsSection = () => null;
const AcpPanel = () => null;
const DiscoveryCard = () => null;
const DISCOVERY_PATH = "/gui/api/connections/discovery";
const showSignInAfterConsole = () => false;
const activateExecutor = async () => ({{}});
const deactivateExecutor = async () => ({{}});
const requestActivation = async () => ({{}});
const stopAllExecutors = async () => ({{}});
"""
    path = tmp_path / "apps-executable.mjs"
    path.write_text(prefix + source + "\nexport { ExecutableChoice, ToolCard };\n", encoding="utf-8")
    return path


@needs_node
def test_the_card_draws_the_buttons_posts_an_empty_body_and_shows_the_version_failure(tmp_path):
    module = component_module(tmp_path)
    result = node(f"""
      const mod = await import({json.dumps(module.as_uri())});
      const rows = {json.dumps([executor_row("claude_cli", chosen_executable={"path": "D:\\Tools\\claude.exe", "version": "2.1.0"}),
                                executor_row("codex_acp")])};
      const items = model.buildAppsView({{ connections: rows }}, null, "simple", null).executors;
      const walk = (node, found = []) => {{
        if (Array.isArray(node)) {{ node.forEach((child) => walk(child, found)); return found; }}
        if (!node || typeof node !== "object") return found;
        found.push(node);
        walk(node.props && node.props.children, found);
        return found;
      }};
      const draw = (item, states) => {{ globalThis.__states = states; globalThis.__hook = 0; globalThis.__set = []; return mod.ExecutableChoice({{ item, token: "t", onRowUpdated: () => {{}}, onActivationsChanged: () => {{}} }}); }};
      const buttons = (tree) => walk(tree).filter((node) => node.type === "button");
      const chosen = draw(items[0], ["idle", null]);
      const plain = draw(items.find((item) => item.id === "codex_acp"), ["idle", null]);
      globalThis.__posts = []; globalThis.__fail = {{ status: 422, code: "invalid_request", details: {{ reason: "version_check_failed" }} }};
      const tree = draw(items[0], ["idle", null]);
      await buttons(tree)[0].props.onClick();
      const failed = globalThis.__set.find((value) => value && typeof value === "object");
      const shown = draw(items[0], ["idle", failed]);
      const card = (() => {{ globalThis.__states = [false, null, false]; globalThis.__hook = 0; globalThis.__set = [];
        return mod.ToolCard({{ item: items[1], allowLaunch: true, consoleSupported: true, token: "t", onRowUpdated: () => {{}},
          onActivationChanged: () => {{}}, onActivationsChanged: () => {{}}, busyAny: false, onBusyChange: () => {{}} }}); }})();
      console.log(JSON.stringify({{
        chosen: buttons(chosen).map((node) => node.props["data-topic"]),
        plain: buttons(plain).map((node) => node.props["data-topic"]),
        posts: globalThis.__posts,
        failed, alert: walk(shown).filter((node) => node.props && node.props.role === "alert").map((node) => node.props.children),
        inCard: walk(card).some((node) => node.type === mod.ExecutableChoice),
      }}));
    """)
    assert result["chosen"] == ["apps.choose_file", "apps.clear_file"]
    assert result["plain"] == ["apps.choose_file"]
    assert result["posts"] == [{"path": "/gui/api/connections/claude_cli/executable/pick", "body": {}}]
    assert result["failed"]["ok"] is False and "did not answer “--version”" in result["failed"]["text"]
    assert result["alert"] and "nothing was saved" in json.dumps(result["alert"])
    assert result["inCard"] is True


def test_the_choice_component_sends_no_path_and_injects_no_html():
    index = (APPS / "index.js").read_text(encoding="utf-8")
    component = index[index.index("function ExecutableChoice"):index.index("const foldedCard")]
    assert "/executable/pick" in component and "/executable/clear" in component
    assert component.count("apiPost(") == 2 and all(call.endswith("token, {})") for call in re.findall(r"apiPost\([^;]*?token, \{\}\)", component))
    assert "innerHTML" not in component and "style=" not in component and "dangerouslySetInnerHTML" not in component
    assert 'helpFor("apps.choose_file"' in component and 'topic="apps.choose_file"' in component
    assert 'helpFor("apps.clear_file"' in component and 'topic="apps.clear_file"' in component


@needs_node
def test_every_new_text_of_the_file_choice_exists_in_english_and_spanish():
    dictionaries = node("console.log(JSON.stringify({ en: Object.keys(dictionaries.en), es: Object.keys(dictionaries.es) }));")
    new = [key for key in dictionaries["en"] if key.startswith("ext.apps.executable.")] + [
        "ext.apps.discovery.scope", "ext.apps.discovery.scope_places"]
    assert len(new) >= 15
    for key in new:
        assert key in dictionaries["es"], key
    help_source = (APPS / "help.js").read_text(encoding="utf-8")
    for topic in ("apps.choose_file", "apps.clear_file"):
        assert f'"{topic}"' in help_source and f"help.{topic}" in dictionaries["es"], topic



# === EXA-T20a: the separate question «Read the effort levels in the help» ===================================================

HELP_READ = {"answer": None, "at": None, "by": None, "allowed": False, "reads": {"codex": [["--help"]], "copilot": [["--help"]]},
             "stored_in": "gui-settings.json", "records": {}}


def help_view(payload, mode="advanced", language="en-US"):
    return node(f"console.log(JSON.stringify(discovery.discoveryView({json.dumps(payload)}, {json.dumps(mode)}).helpRead));",
                language=language)


@needs_node
@pytest.mark.parametrize("language, title, labels, withdraw", [
    ("en-US", "Read the effort levels in the help of Codex and Copilot", ["Read the help", "Not now"], "Stop reading the help"),
    ("es-ES", "Leer los niveles de esfuerzo en la ayuda de Codex y Copilot", ["Leer la ayuda", "Ahora no"], "Dejar de leer la ayuda"),
])
def test_an_old_search_yes_shows_the_help_question_apart_and_unanswered(language, title, labels, withdraw):
    for payload in (discovery(answer="accepted"), discovery(answer="accepted", help_read=HELP_READ)):
        view = help_view(payload, language=language)
        assert view["visible"] is True and view["state"] == "unanswered" and view["answer"] is None
        assert view["title"] == title and [button["label"] for button in view["buttons"]] == labels
        assert [button["answer"] for button in view["buttons"]] == ["accepted", "declined"]
    accepted = help_view(discovery(answer="accepted", help_read={**HELP_READ, "answer": "accepted", "allowed": True,
                                                                  "at": "2026-12-10T08:00:00+00:00"}), language=language)
    assert accepted["state"] == "accepted" and [button["label"] for button in accepted["buttons"]] == [withdraw]
    assert accepted["buttons"][0]["answer"] == "declined" and accepted["answered"]


@needs_node
def test_the_help_question_waits_for_the_search_question_and_lists_its_commands_only_in_advanced_mode():
    assert help_view(discovery(help_read=HELP_READ))["visible"] is False
    assert help_view(discovery(answer="declined", help_read=HELP_READ))["visible"] is False
    declined_search = help_view(discovery(answer="declined", help_read={**HELP_READ, "answer": "accepted"}))
    assert declined_search["visible"] is True and declined_search["waiting"] == "It runs only while the search for apps is on."
    advanced = help_view(discovery(answer="accepted", help_read=HELP_READ))
    assert advanced["commands"] == ["codex --help", "copilot --help"]
    assert advanced["note"].startswith("The help text is never saved, shown or sent to a model.")
    assert help_view(discovery(answer="accepted", help_read=HELP_READ), mode="simple")["commands"] == []


@needs_node
@pytest.mark.parametrize("language, listed, none_found", [
    ("en-US", "Copilot: levels read from its help (version 1.0.124), not checked yet: low, high.",
     "Codex: its help (version 0.9.0) lists no effort levels."),
    ("es-ES", "Copilot: niveles leídos de su ayuda (versión 1.0.124), sin comprobar: low, high.",
     "Codex: su ayuda (versión 0.9.0) no lista niveles de esfuerzo."),
])
def test_a_read_help_adds_one_short_line_per_app(language, listed, none_found):
    records = {"copilot": {"version": "1.0.124", "levels": ["low", "high"], "outcome": "listed_in_help"},
               "codex": {"version": "0.9.0", "levels": [], "outcome": "none_found"}}
    view = help_view(discovery(answer="accepted", help_read={**HELP_READ, "answer": "accepted", "records": records}),
                     mode="simple", language=language)
    assert [line["text"] for line in view["levels"]] == [none_found, listed]


@needs_node
def test_the_help_body_carries_only_the_help_answer():
    bodies = node("console.log(JSON.stringify([discovery.helpReadBody('accepted'), discovery.helpReadBody('declined'), discovery.helpReadBody('x')]));")
    assert bodies == [{"help_read": "accepted"}, {"help_read": "declined"}, {"help_read": "declined"}]


def test_only_a_press_writes_the_help_answer_through_the_one_put_of_the_card():
    card = (APPS / "discovery.js").read_text(encoding="utf-8")
    assert card.count("apiPut(") == 1 and card.count("onClick=${() => sendHelp(") == 3 and "helpReadBody(" in card
    for topic in ("apps.help_read", "apps.help_read_accept", "apps.help_read_decline", "apps.help_read_withdraw"):
        assert f'topic="{topic}"' in card, topic
    help_source = (APPS / "help.js").read_text(encoding="utf-8")
    spanish = (APPS / "i18n.js").read_text(encoding="utf-8")
    for topic in ("apps.help_read", "apps.help_read_accept", "apps.help_read_decline", "apps.help_read_withdraw"):
        assert f'"{topic}"' in help_source and f'"help.{topic}"' in spanish, topic
