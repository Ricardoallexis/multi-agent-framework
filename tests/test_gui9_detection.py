"""Apps cards reflect measured version and activation evidence."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "multiagent" / "gui" / "static" / "extensions" / "apps" / "model.js"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_apps_view_shows_version_context_and_activation_conflicts():
    payload = {
        "connections": [
            {
                "id": "claude_cli",
                "installed": True,
                "version": None,
                "version_result": "timed_out",
                "detection_context": "packaged_process",
                "windows_package_path": True,
                "session": "signed_in",
                "enabled": False,
                "available": False,
                "reason": "version_check_failed",
                "checked_at": "2026-11-25T17:00:00+00:00",
            },
            {
                "id": "codex_cli",
                "installed": False,
                "version": None,
                "version_result": "probe_failed",
                "session": "signed_in",
                "enabled": False,
                "available": False,
                "reason": "not_installed",
                "missing_step": "install",
                "checked_at": "2026-11-25T17:00:00+00:00",
            },
            {
                "id": "copilot_cli",
                "installed": True,
                "version": None,
                "version_result": "uninterpretable",
                "session": "unknown",
                "enabled": False,
                "available": False,
                "reason": "version_check_failed",
                "checked_at": "2026-11-25T17:00:00+00:00",
            },
        ]
    }
    module_url = json.dumps(MODEL.as_uri())
    payload_json = json.dumps(payload)
    script = f"""
      import {{ buildAppsView }} from {module_url};
      const payload = {payload_json};
      const activations = {{ executors: [
        {{ id: "claude_cli", state: "ready" }},
        {{ id: "codex_cli", state: "ready" }},
        {{ id: "copilot_cli", state: "ready" }},
      ] }};
      console.log(JSON.stringify(buildAppsView(payload, null, "advanced", activations).executors));
    """
    completed = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    entries = json.loads(completed.stdout)
    claude, codex, copilot = entries

    assert claude["version"] == "Versión no comprobada · no respondió a tiempo"
    assert claude["installed"] == "Encontrado en el contexto de esta app; no se verificó su disponibilidad fuera de ella"
    assert claude["checkedAt"] == "2026-11-25T17:00:00+00:00"
    assert claude["chip"]["status"] == "conflict"
    assert claude["activation"]["state"] == "conflict" and claude["activation"]["actions"] == []
    assert codex["version"] == "Versión no comprobada · no se pudo ejecutar"
    assert codex["installed"] == "No"
    assert codex["chip"]["status"] == "conflict"
    assert codex["activation"]["state"] == "conflict" and codex["activation"]["actions"] == []
    assert copilot["version"] == "Versión no comprobada · respuesta no reconocida"
    displayed = json.dumps(entries, ensure_ascii=False)
    assert all(code not in displayed for code in ("probe_failed", "timed_out", "uninterpretable"))


# --- EXA-T17: the program the person chose is the one measured ------------------------------------------------------------

class NoOllama:
    """A local Ollama that is running on this machine must not be asked (the real adapter waits up to 5 s)."""

    def health(self):
        return {"available": False}


def _services(tmp_path):
    """Mock services that read nothing of the machine running the tests: the app folders are empty folders in tmp_path
    (the quota check reads ~/.claude, ~/.codex, ~/.copilot and the agy folder) and the local Ollama is a double."""
    from multiagent.config import Settings
    from multiagent.services import ApplicationServices

    homes = tmp_path / "homes"
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "token" / "gui-token",
                        gui_claude_home=homes / "claude", gui_codex_home=homes / "codex",
                        gui_copilot_home=homes / "copilot", gui_antigravity_home=homes / "agy")
    services = ApplicationServices.create(settings, dry_run=True)
    services.system.adapters["ollama"] = NoOllama()
    return services


def _program(folder: Path, name: str) -> Path:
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


class RecordingDetector:
    """The shape of ``setup.detect.detect``; it records its keyword arguments and never runs anything."""

    def __init__(self):
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        apps = [{"app": app, "detection": "detected", "executable_found": True, "version": "2.1.0",
                 "version_result": "observed", "session": {"state": "signed_in"}}
                for app in ("claude", "codex", "copilot", "agy")]
        return {"observed_at": "2026-12-07T20:00:00+00:00",
                "contexts": {"packaged_process": {"state": "measured", "apps": apps}}}


def test_detection_measures_the_chosen_program_and_the_row_names_it(tmp_path):
    services = _services(tmp_path)
    try:
        connections = services.connections
        detector = RecordingDetector()
        connections.detector = detector
        connections.list()
        assert detector.calls and all("configured_paths" not in call for call in detector.calls)   # nothing chosen: as before

        program = _program(tmp_path / "tools", program_file("claude"))
        connections.version_check = lambda executable, cwd: ("2.1.0", "observed")
        detector.calls.clear()
        saved = connections.pick_executable("claude_cli", picker=lambda **kwargs: str(program))
        assert saved["cancelled"] is False
        assert saved["connection"]["chosen_executable"]["version"] == "2.1.0"      # the card is measured again at once
        connections.set_discovery("accepted")                                       # every app is measured again
        rows = {row["id"]: row for row in connections.list()["connections"]}
        assert detector.calls and all(call.get("configured_paths") == {"claude": str(program)} for call in detector.calls)
        assert any(call.get("app") == "claude" for call in detector.calls) and any("app" not in call for call in detector.calls)
        assert Path(rows["claude_cli"]["chosen_executable"]["path"]) == program
        assert rows["claude_cli"]["chosen_executable"]["version"] == "2.1.0"
        assert rows["codex_cli"]["chosen_executable"] is None and "chosen_executable" not in rows["gemini"]
    finally:
        services.runs.close()


def test_a_saved_file_that_is_not_well_formed_is_ignored(tmp_path):
    services = _services(tmp_path)
    try:
        local = services.settings.local_dir
        local.mkdir(parents=True, exist_ok=True)
        program = _program(tmp_path / "tools", program_file("codex"))
        (local / "cli-rutas.json").write_text(json.dumps({"schema": "maf.cli-paths/1", "paths": {
            "claude_cli": {"path": "relative/claude.exe"},                  # not absolute
            "copilot_cli": {"path": str(program)},                          # another CLI's name
            "gemini": {"path": str(program)},                               # not a CLI
            "codex_cli": {"path": str(program), "version": "0.9.1"},        # the only good one
        }}), encoding="utf-8")
        assert services.connections.configured_paths() == {"codex": str(program)}
        (local / "cli-rutas.json").write_text("{ not json", encoding="utf-8")
        assert services.connections.configured_paths() == {}
    finally:
        services.runs.close()


def test_choosing_and_removing_a_program_search_nothing_without_the_consent_and_record_no_path(tmp_path):
    services = _services(tmp_path)
    try:
        connections = services.connections
        detector = RecordingDetector()
        connections.detector = detector
        connections.require_discovery_consent = True              # «Search for apps» not answered, as with the real detector
        checked = []
        connections.version_check = lambda executable, cwd: checked.append(executable) or ("2.1.0", "observed")
        program = _program(tmp_path / "chosen-place", program_file("claude"))
        saved = connections.pick_executable("claude_cli", picker=lambda **kwargs: str(program))
        assert saved["cancelled"] is False and saved["connection"]["discovery"] == "consent_required"
        assert connections.clear_executable("claude_cli")["cleared"] is True
        assert checked == [str(program)] and detector.calls == []          # only «--version» of the chosen file ran
        events = [event for event in services.tasks.store.events(limit=500)
                  if event["type"] in ("connection.executable_chosen", "connection.executable_cleared")]
        assert [event["type"] for event in events] == ["connection.executable_chosen", "connection.executable_cleared"]
        assert "chosen-place" not in json.dumps(events, default=str)        # the program's name, never its path
    finally:
        services.runs.close()


def test_the_saved_choices_are_checked_against_the_framework_folders_once_until_the_file_changes(tmp_path, monkeypatch):
    services = _services(tmp_path)
    try:
        connections = services.connections
        connections.version_check = lambda executable, cwd: ("2.1.0", "observed")
        program = _program(tmp_path / "tools", program_file("codex"))
        connections.pick_executable("codex_cli", picker=lambda **kwargs: str(program))
        checks = []
        folders = connections._forbidden_folders
        monkeypatch.setattr(connections, "_forbidden_folders", lambda: checks.append(1) or folders())
        for _ in range(5):                       # one list of the connections reads the choices several times
            assert connections.configured_paths() == {"codex": str(program)}
        assert len(checks) <= 1                  # each check resolves every framework folder: slow with many worktrees
        saved = services.settings.local_dir / "cli-rutas.json"
        raw = json.loads(saved.read_text(encoding="utf-8"))
        raw["paths"]["codex_cli"]["path"] = "relative/" + program_file("codex")
        saved.write_text(json.dumps(raw), encoding="utf-8")
        assert connections.configured_paths() == {}                         # a change of the file by hand is read again
        connections.pick_executable("codex_cli", picker=lambda **kwargs: str(program))
        assert connections.configured_paths() == {"codex": str(program)}    # and so is the person's own change
    finally:
        services.runs.close()


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_card_with_a_chosen_program_keeps_the_readable_version_failure():
    rows = {"connections": [{"id": "claude_cli", "installed": True, "version": None, "version_result": "probe_failed",
                             "session": "unknown", "enabled": False, "available": False, "reason": "version_check_failed",
                             "chosen_executable": {"path": r"D:\Tools\claude.exe", "version": "2.1.0"}}]}
    script = f"""
      import {{ buildAppsView }} from {json.dumps(MODEL.as_uri())};
      const item = buildAppsView({json.dumps(rows)}, null, "simple", null).executors[0];
      console.log(JSON.stringify({{ version: item.version, line: item.executable.line,
        buttons: item.executable.buttons.map((button) => button.label) }}));
    """
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", timeout=60)
    assert completed.returncode == 0, completed.stderr
    item = json.loads(completed.stdout)
    assert item["version"] == "Versión no comprobada · no se pudo ejecutar"
    assert item["line"] == r"Programa que elegiste: D:\Tools\claude.exe (versión 2.1.0)"
    assert item["buttons"] == ["Elegir archivo…", "Quitar ruta elegida"]


def test_detection_runs_no_program(tmp_path, monkeypatch):
    from multiagent.executors import process

    def refuse(*args, **kwargs):
        raise AssertionError("this test must not start a program")

    monkeypatch.setattr(process, "start", refuse)
    monkeypatch.setattr(process, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    services = _services(tmp_path)
    try:
        services.connections.detector = RecordingDetector()
        rows = services.connections.list()["connections"]
        assert {row["id"] for row in rows} >= {"claude_cli", "ollama"}
        ollama = next(row for row in rows if row["id"] == "ollama")
        assert ollama["id"] == "ollama"
    finally:
        services.runs.close()
