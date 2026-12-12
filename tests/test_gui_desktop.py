# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""APP-T01: the GUI in a window of its own (pywebview), its native dialogs and the opt-in Start-menu shortcut.

Nothing here opens a real window, dialog, message box or console handler, reads the real registry, or writes a shortcut
outside ``tmp_path``: pywebview is ``FakeWebview`` (its windows are ``FakeWindow``), the server is ``FakeServer`` (or a
real uvicorn on a free port, with no window), and the shortcut's COM objects are ctypes doubles. pywebview is not
installed for these tests. A double cannot prove the Authenticode signature of ``pythonw.exe``, the look of the window in
light and dark, or what Norton does with the shortcut: those are checked by hand on Windows.
"""
from __future__ import annotations

import ctypes
import enum
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import threading
import tomllib
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import multiagent
from multiagent.api import create_app
from multiagent.config import PROJECT_ROOT, Settings
from multiagent.gui import STATIC_DIR, desktop, desktop_picker, events
from multiagent.gui import __main__ as gui_main
from multiagent.gui.security import APPROVAL_COOKIE
from multiagent.gui.token import ensure_token, read_token
from multiagent.services import ApplicationServices

ROOT = Path(__file__).resolve().parents[1]
JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="ctypes COM callbacks exist only on Windows")
PORT = 8123
ORIGIN = f"http://127.0.0.1:{PORT}"
# pywebview's own rule for a file filter of create_file_dialog: "Description (*.ext;*.ext)".
PYWEBVIEW_FILTER = re.compile(r"^([\w ]+)\((\*(?:\.(?:\w+|\*))*(?:;\*\.\w+)*)\)$")


# ---------------------------------------------------------------- doubles
class FakeWindow:
    """A pywebview window: it records the dialogs it was asked for and answers with ``answer`` (a value or a callable)."""

    def __init__(self, title: str, url: str, js_api, kwargs: dict):
        self.title, self.url, self.js_api, self.kwargs = title, url, js_api, kwargs
        self.current_url = url
        self.dialogs: list[dict] = []
        self.answer = None
        self.destroyed = False

    def get_current_url(self):
        return self.current_url

    def create_file_dialog(self, dialog_type=None, directory="", allow_multiple=False, save_filename="", file_types=()):
        self.dialogs.append({"type": dialog_type, "allow_multiple": allow_multiple, "file_types": tuple(file_types)})
        return self.answer() if callable(self.answer) else self.answer

    def destroy(self):
        self.destroyed = True


class FakeWebview:
    """The pywebview module: ``start`` plays ``page`` (what the person does in the window) and returns, as when the
    person closes the window; ``start_error`` makes it fail instead."""

    class FileDialog(enum.IntEnum):
        OPEN = 10
        FOLDER = 20
        SAVE = 30

    def __init__(self, page=None, start_error: Exception | None = None):
        self.page, self.start_error = page, start_error
        self.windows: list[FakeWindow] = []
        self.started: list[dict] = []
        self.backends_while_open: tuple = ()

    def create_window(self, title, url=None, js_api=None, **kwargs):
        window = FakeWindow(title, url, js_api, kwargs)
        self.windows.append(window)
        return window

    def start(self, func=None, args=None, **kwargs):
        self.started.append(kwargs)
        self.backends_while_open = (desktop_picker._CUSTOM_FOLDER_BACKEND, desktop_picker._CUSTOM_FILE_BACKEND)
        if self.start_error is not None:
            raise self.start_error
        if self.page is not None:
            self.page(self.windows[-1])


class FakeServer:
    """The local server on its thread: it records whether it was stopped (and waited for, in the browser fallback)."""
    instances: list["FakeServer"] = []

    def __init__(self, app, *, host: str, port: int):
        self.app, self.host, self.port = app, host, port
        self.stopped = self.waited = False
        FakeServer.instances.append(self)

    def wait_started(self, timeout: float) -> bool:
        return True

    def wait_closed(self) -> None:
        self.waited = True

    def stop(self) -> None:
        self.stopped = True


class FakeKernel32:
    def __init__(self, calls: list):
        self.calls = calls

    def SetConsoleCtrlHandler(self, callback, add):
        self.calls.append((callback, bool(add)))
        return 1


@pytest.fixture(autouse=True)
def nothing_real(monkeypatch):
    """Every path that could reach Windows or pywebview goes to a double, and fails the test if it is reached anyway."""
    def never(what):
        def fail(*args, **kwargs):
            pytest.fail(f"{what} was used for real")
        return fail

    monkeypatch.setattr(desktop, "load_webview", lambda: (_ for _ in ()).throw(ImportError("no pywebview in tests")))
    monkeypatch.setattr(desktop, "_read_registry_value", never("the registry"))
    monkeypatch.setattr(desktop, "_message_box", never("a message box"))
    monkeypatch.setattr(desktop, "_ole32", never("COM"))
    monkeypatch.setattr(desktop, "_kernel32", lambda: FakeKernel32([]))
    monkeypatch.setattr(desktop_picker, "_CUSTOM_FOLDER_BACKEND", None)
    monkeypatch.setattr(desktop_picker, "_CUSTOM_FILE_BACKEND", None)
    FakeServer.instances.clear()
    events.reset_shutdown()
    yield
    events.reset_shutdown()


@pytest.fixture
def desktop_env(tmp_path, monkeypatch):
    """``gui_main.run`` up to the window: a private home and local folder, a free port, the fake server, Windows with
    WebView2, and recorders in place of the browser and of the blocking ``serve``."""
    import multiagent.cli

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(multiagent.cli, "_check_port_free", lambda host, port: None)
    for name, value in (("APP_HOST", "127.0.0.1"), ("LOCAL_DIR", str(tmp_path / "local")), ("WORKER_ENABLED", "false"),
                        ("GUI_TOKEN_FILE", str(home / ".multiagent" / "gui-token")), ("MOCK_MODE", "true"),
                        ("GEMINI_API_KEY", ""), ("OPENAI_API_KEY", "")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(desktop, "ServerThread", FakeServer)
    monkeypatch.setattr(desktop, "on_windows", lambda: True)
    monkeypatch.setattr(desktop, "webview2_build", lambda read=None: "143.0.3650.80")
    opened: list[str] = []
    served: list[dict] = []
    monkeypatch.setattr(gui_main, "open_in_browser", opened.append)
    monkeypatch.setattr(gui_main, "serve", lambda app, **kwargs: served.append(kwargs))
    return SimpleNamespace(home=home, local=tmp_path / "local", token_file=home / ".multiagent" / "gui-token",
                           opened=opened, served=served)


def use(monkeypatch, fake: FakeWebview) -> FakeWebview:
    monkeypatch.setattr(desktop, "load_webview", lambda: fake)
    return fake


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------- the window, its token and its approvals
def test_the_window_opens_the_gui_without_the_token_in_its_address(desktop_env, monkeypatch, capsys):
    seen = {}

    def page(window):
        seen["first"] = window.js_api.consume_bootstrap()
        seen["second"] = window.js_api.consume_bootstrap()

    fake = use(monkeypatch, FakeWebview(page))
    assert gui_main.run(port=PORT) == "window"
    token = read_token(desktop_env.token_file)   # sealed with DPAPI on Windows (SEC-T06): never read it as text
    window = fake.windows[0]
    assert window.url == ORIGIN + "/gui/" and "#" not in window.url and token not in window.url
    assert seen["first"]["token"] == token and seen["first"]["approval"]   # handed over once...
    assert seen["second"] is None                                          # ...and never again
    assert [name for name in dir(window.js_api) if not name.startswith("_")] == ["consume_bootstrap"]
    assert window.kwargs.get("text_select") is True
    # Edge WebView2 is forced: pywebview never picks its obsolete mshtml engine on its own.
    assert fake.started == [{"gui": "edgechromium", "private_mode": False,
                             "storage_path": str(desktop_env.local / "desktop-window")}]
    out = capsys.readouterr().out
    assert token not in out and "#token=" not in out and f"{ORIGIN}/gui/" in out
    # Closing the window stops the server and unplugs the window's dialogs; the browser never opened.
    assert FakeServer.instances[0].stopped and desktop_env.opened == [] and desktop_env.served == []
    assert all(fake.backends_while_open)
    assert desktop_picker._CUSTOM_FOLDER_BACKEND is None and desktop_picker._CUSTOM_FILE_BACKEND is None


def test_the_window_takes_the_approvals_session_with_the_code_of_its_bridge(desktop_env, monkeypatch):
    """SEC-T06 needs it: the window exchanges the start-up approvals code as the browser tab does."""
    seen = {}

    def page(window):
        boot = window.js_api.consume_bootstrap()
        with TestClient(FakeServer.instances[0].app, base_url=ORIGIN) as client:
            first = client.post("/gui/api/approvals/session", headers=bearer(boot["token"]), json={"code": boot["approval"]})
            again = client.post("/gui/api/approvals/session", headers=bearer(boot["token"]), json={"code": boot["approval"]})
        seen.update(first=first.status_code, cookie=first.headers.get("set-cookie", ""), again=again.status_code)

    use(monkeypatch, FakeWebview(page))
    assert gui_main.run(port=PORT) == "window"
    assert seen["first"] == 200 and seen["cookie"].startswith(APPROVAL_COOKIE + "=")
    assert "httponly" in seen["cookie"].lower() and "samesite=strict" in seen["cookie"].lower()
    assert seen["again"] == 409   # one exchange per start, as in the browser


@pytest.mark.parametrize("address", [
    "http://127.0.0.1:9999/gui/",              # another port
    "http://localhost:8123/gui/",               # another host name for the same machine
    "https://127.0.0.1:8123/gui/",              # another scheme
    "http://127.0.0.1:8123/elsewhere/",         # the same server, outside the GUI
    "https://example.com/gui/",                 # a page that is not the GUI at all
    "http://user@127.0.0.1:8123/gui/",          # credentials in the address
    None,                                       # the window could not say
])
def test_the_bridge_answers_only_the_gui_page_and_only_once(address):
    window = FakeWindow("title", ORIGIN + "/gui/", None, {})
    bridge = desktop.Bridge(token="tok", approval="code", origin=ORIGIN)
    bridge._window = window
    window.current_url = address
    assert bridge.consume_bootstrap() is None
    window.current_url = ORIGIN + "/gui/#new"   # the GUI itself still gets it afterwards
    assert bridge.consume_bootstrap() == {"token": "tok", "approval": "code"}
    assert bridge.consume_bootstrap() is None


def test_a_bridge_without_its_window_answers_nothing():
    assert desktop.Bridge(token="tok", approval="code", origin=ORIGIN).consume_bootstrap() is None


def test_the_bridge_serves_an_ipv6_gui_once_across_threads_and_never_raises():
    origin = "http://[::1]:8123"
    window = FakeWindow("title", origin + "/gui/", None, {})
    bridge = desktop.Bridge(token="tok", approval="code", origin=origin)
    bridge._window = window
    window.current_url = "http://[::1"                     # an address that does not parse gets nothing, no error
    assert bridge.consume_bootstrap() is None
    window.current_url = origin + "/gui/#new"
    gate = threading.Barrier(8)
    answers: list = []

    def take():
        gate.wait(timeout=5)
        answers.append(bridge.consume_bootstrap())

    threads = [threading.Thread(target=take) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert len(answers) == 8 and answers.count(None) == 7
    assert [answer for answer in answers if answer] == [{"token": "tok", "approval": "code"}]
    asked = []
    window.get_current_url = lambda: asked.append(1) or origin + "/gui/"
    assert bridge.consume_bootstrap() is None and asked == []   # once taken, the window is not even asked


# ---------------------------------------------------------------- the browser fallback and --desktop / --browser
def test_without_pywebview_the_gui_opens_in_the_browser(desktop_env, capsys):
    assert gui_main.run(port=PORT) == "browser_fallback"
    token = read_token(desktop_env.token_file)   # sealed with DPAPI on Windows (SEC-T06): never read it as text
    assert desktop_env.opened == [f"{ORIGIN}/gui/#token={token}&approval=" + desktop_env.opened[0].split("approval=")[1]]
    assert len(desktop_env.served) == 1 and FakeServer.instances == []
    out = capsys.readouterr().out
    assert desktop.PYWEBVIEW_REQUIREMENT in out and "-m pip install" in out and "Opening the browser instead" in out


def test_without_webview2_the_window_never_starts_in_another_engine(desktop_env, monkeypatch, capsys):
    fake = use(monkeypatch, FakeWebview())
    monkeypatch.setattr(desktop, "webview2_build", lambda read=None: None)
    assert gui_main.run(port=PORT) == "browser_fallback"
    assert fake.windows == [] and fake.started == []
    assert len(desktop_env.opened) == 1 and "#token=" in desktop_env.opened[0]
    assert "WebView2" in capsys.readouterr().out


def test_outside_windows_the_window_is_not_tried(desktop_env, monkeypatch):
    loaded = []
    monkeypatch.setattr(desktop, "on_windows", lambda: False)
    monkeypatch.setattr(desktop, "load_webview", lambda: loaded.append(1) or FakeWebview())
    assert gui_main.run(port=PORT) == "browser_fallback"
    assert loaded == [] and len(desktop_env.opened) == 1


def test_the_browser_flag_keeps_the_flow_of_today(desktop_env, monkeypatch):
    loaded = []
    monkeypatch.setattr(desktop, "load_webview", lambda: loaded.append(1) or FakeWebview())
    assert gui_main.run(port=PORT, open_with="browser") == "browser"
    assert loaded == [] and len(desktop_env.opened) == 1 and "#token=" in desktop_env.opened[0]
    assert gui_main.run(port=PORT, no_browser=True) == "no_browser" and len(desktop_env.opened) == 1


def test_the_desktop_flag_fails_with_an_actionable_message_and_creates_nothing(desktop_env, capsys):
    with pytest.raises(RuntimeError) as refused:
        gui_main.run(port=PORT, open_with="window")
    message = str(refused.value)
    assert desktop.PYWEBVIEW_REQUIREMENT in message and "-m pip install" in message and "--desktop" in message
    assert not desktop_env.token_file.exists() and not desktop_env.local.exists()
    assert desktop_env.opened == [] and desktop_env.served == []
    with pytest.raises(SystemExit) as stopped:          # `python -m multiagent.gui --desktop`: the message, no traceback
        gui_main.main(["--desktop"])
    assert str(stopped.value).startswith("ERROR: ") and desktop.PYWEBVIEW_REQUIREMENT in str(stopped.value)


def test_desktop_and_no_browser_cannot_go_together(desktop_env):
    with pytest.raises(ValueError, match="--no-browser"):
        gui_main.run(port=PORT, open_with="window", no_browser=True)
    with pytest.raises(ValueError):
        gui_main.run(port=PORT, open_with="tab")


def test_a_window_that_cannot_start_falls_back_to_the_running_server(desktop_env, monkeypatch, capsys):
    fake = use(monkeypatch, FakeWebview(start_error=RuntimeError("no .NET here")))
    assert gui_main.run(port=PORT) == "browser_fallback"
    server = FakeServer.instances[0]
    assert server.waited and server.stopped and len(desktop_env.opened) == 1 and "#token=" in desktop_env.opened[0]
    assert desktop_picker._CUSTOM_FOLDER_BACKEND is None   # no dialog of a window that never opened
    assert "no .NET here" in capsys.readouterr().out
    # With --desktop the same failure is an error, and the server it started is stopped.
    FakeServer.instances.clear()
    desktop_env.opened.clear()
    fake.start_error = RuntimeError("still no .NET")
    with pytest.raises(RuntimeError, match="still no .NET"):
        gui_main.run(port=PORT, open_with="window")
    assert FakeServer.instances[0].stopped and not FakeServer.instances[0].waited and desktop_env.opened == []


def test_the_server_thread_serves_and_stops_cleanly():
    import httpx
    from fastapi import FastAPI

    app = FastAPI()

    @app.get("/ping")
    def ping():
        return {"ok": True}

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = desktop.ServerThread(app, host="127.0.0.1", port=port)
    try:
        assert server.wait_started(20)
        assert httpx.get(f"http://127.0.0.1:{port}/ping", timeout=5).json() == {"ok": True}
    finally:
        server.stop()
    assert not server._thread.is_alive() and events.is_shutting_down()   # open streams are told to end


# ---------------------------------------------------------------- the window's dialogs behind the same routes
def _settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                    gemini_api_key="", openai_api_key="", openai_enabled=False,
                    gui_token_file=tmp_path / "token" / "gui-token")


@pytest.fixture(autouse=True)
def _dialogs_reopen_after_each_window():
    yield
    desktop_picker.allow_dialogs()      # run_window ends in the closing state; later tests open dialogs again


@pytest.fixture
def folder_app(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "ServerThread", FakeServer)
    # GUI5-T47: with an interactive desktop the window's dialogs are the COM ones; these tests drive the window's own.
    monkeypatch.setattr(desktop_picker, "_is_interactive_desktop", lambda: False)
    settings = _settings(tmp_path)
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    app = create_app(services=services)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    yield SimpleNamespace(app=app, token=token, settings=settings, workspace=workspace, tmp=tmp_path)
    services.runs.close()


def _open_window(env, page, **overrides) -> str:
    options = dict(host="127.0.0.1", port=PORT, base_url=ORIGIN + "/gui/", token=env.token, approval="code",
                   webview=FakeWebview(page), storage_dir=env.tmp / "profile", browser_url="unused",
                   open_browser=lambda url: pytest.fail("the browser opened"))
    options.update(overrides)
    return desktop.run_window(env.app, **options)


def test_the_folder_button_uses_the_window_dialog_behind_the_same_route(folder_app, monkeypatch):
    env = folder_app
    valid = env.workspace / "site"
    valid.mkdir()
    linked = env.workspace / "linked"
    (linked / "inner").mkdir(parents=True)
    real_lstat = os.lstat

    def lstat(path, *args, **kwargs):   # ``linked`` is a junction (IO_REPARSE_TAG_MOUNT_POINT) for the folder rules
        if os.path.normcase(os.path.normpath(str(path))) == os.path.normcase(os.path.normpath(str(linked))):
            return SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_reparse_tag=0xA0000003)
        return real_lstat(path, *args, **kwargs)

    seen = {}

    def page(window):
        with TestClient(env.app, base_url=ORIGIN) as client:
            def pick(answer, body=None):
                window.answer = answer
                response = client.post("/gui/api/project-folders/pick", headers=bearer(env.token),
                                       json={} if body is None else body)
                return response.status_code, response.json()

            seen["cancel"] = pick(None)
            seen["valid"] = pick((str(valid),))                    # pywebview answers with a tuple of paths
            seen["relative"] = pick(("relative-folder",))
            monkeypatch.setattr(os, "lstat", lstat)
            seen["link"] = pick((str(linked / "inner"),))
            monkeypatch.setattr(os, "lstat", real_lstat)
            seen["framework"] = pick((str(PROJECT_ROOT),))
            asked = len(window.dialogs)
            seen["body"] = pick((str(valid),), body={"path": str(valid)})
            seen["asked_for_body"] = len(window.dialogs) - asked
            seen["dialogs"] = list(window.dialogs)

    assert _open_window(env, page) == "window"
    assert seen["cancel"] == (200, {"cancelled": True, "folder": None})
    status, body = seen["valid"]
    assert status == 200 and body["folder"]["path"] == str(valid.resolve()) and body["folder"]["permission"] == "read"
    assert seen["relative"][0] == 422 and seen["relative"][1]["detail"]["details"]["reason"] == "folder_invalid"
    assert seen["link"][0] == 409 and seen["link"][1]["detail"]["details"]["reason"] == "folder_link_forbidden"
    status, body = seen["framework"]
    assert status == 200 and "framework_folder" in {item["code"] for item in body["folder"]["warnings"]}  # a warning only
    assert seen["body"][0] == 422 and seen["asked_for_body"] == 0     # a path in the request never opens anything
    assert {(d["type"], d["allow_multiple"]) for d in seen["dialogs"]} == {(FakeWebview.FileDialog.FOLDER, False)}


def test_a_second_dialog_is_refused_while_the_window_dialog_is_open(folder_app):
    env = folder_app
    entered, release = threading.Event(), threading.Event()
    seen = {}

    def slow():
        entered.set()
        release.wait(timeout=5)
        return (str(env.workspace),)

    def page(window):
        window.answer = slow
        with TestClient(env.app, base_url=ORIGIN) as client:
            first = {}
            worker = threading.Thread(target=lambda: first.update(
                response=client.post("/gui/api/project-folders/pick", headers=bearer(env.token), json={})))
            worker.start()
            assert entered.wait(timeout=5)
            try:
                second = client.post("/gui/api/project-folders/pick", headers=bearer(env.token), json={})
                program = client.post("/gui/api/connections/codex_cli/executable/pick", headers=bearer(env.token), json={})
            finally:
                release.set()
                worker.join(timeout=5)
            seen.update(first=first["response"].status_code, second=second.status_code,
                        reason=second.json()["detail"]["details"]["reason"], program=program.status_code,
                        dialogs=len(window.dialogs))

    assert _open_window(env, page) == "window"
    assert seen == {"first": 200, "second": 409, "reason": "dialog_already_open", "program": 409, "dialogs": 1}


def test_the_program_button_uses_the_window_dialog_and_keeps_the_server_refusals(folder_app, monkeypatch):
    from multiagent.services.connections import CLI_PROGRAMS, program_file_names

    env = folder_app
    name = program_file_names(CLI_PROGRAMS["codex_cli"])[0]
    elsewhere = env.tmp / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(env.workspace)       # the working folder of the server
    seen = {}

    def page(window):
        with TestClient(env.app, base_url=ORIGIN) as client:
            def pick(answer, body=None):
                window.answer = answer
                response = client.post("/gui/api/connections/codex_cli/executable/pick", headers=bearer(env.token),
                                       json={} if body is None else body)
                return response.status_code, response.json()

            seen["cancel"] = pick(None)
            seen["cwd"] = pick((str(env.workspace / name),))
            seen["framework"] = pick((str(PROJECT_ROOT / name),))
            seen["wrong_name"] = pick((str(elsewhere / "notepad.exe"),))
            asked = len(window.dialogs)
            seen["body"] = pick((str(elsewhere / name),), body={"path": str(elsewhere / name)})
            seen["asked_for_body"] = len(window.dialogs) - asked
            seen["dialogs"] = list(window.dialogs)

    assert _open_window(env, page) == "window"
    assert seen["cancel"] == (200, {"cancelled": True})

    def reason(answer):
        return answer[1]["detail"]["details"]["reason"]

    assert seen["cwd"][0] >= 400 and reason(seen["cwd"]) == "executable_in_forbidden_folder"
    assert seen["framework"][0] >= 400 and reason(seen["framework"]) == "executable_in_forbidden_folder"
    assert seen["wrong_name"][0] >= 400 and reason(seen["wrong_name"]) == "executable_name_mismatch"
    assert seen["body"][0] == 422 and seen["asked_for_body"] == 0     # a path in the request never opens anything
    assert {(d["type"], d["allow_multiple"]) for d in seen["dialogs"]} == {(FakeWebview.FileDialog.OPEN, False)}
    assert all(PYWEBVIEW_FILTER.match(item) for d in seen["dialogs"] for item in d["file_types"])


def test_the_program_picker_uses_the_window_file_dialog_with_filters_pywebview_accepts():
    window = FakeWindow("title", ORIGIN + "/gui/", None, {})
    desktop_picker.set_file_backend(desktop.file_dialog(window, FakeWebview))
    try:
        window.answer = (r"C:\Tools\codex-acp.cmd",)
        chosen = desktop_picker.pick_file(title="Select the codex-acp program",
                                          filters=[("codex-acp", "codex-acp.exe;codex-acp.cmd;codex-acp.bat")])
        window.answer = None
        cancelled = desktop_picker.pick_file(filters=[("claude", "claude.exe")])
    finally:
        desktop_picker.set_file_backend(None)
    assert chosen == r"C:\Tools\codex-acp.cmd" and cancelled is None
    first = window.dialogs[0]
    assert first["type"] == FakeWebview.FileDialog.OPEN and first["allow_multiple"] is False
    assert first["file_types"] == ("codex acp (*.exe;*.cmd;*.bat)",)
    assert all(PYWEBVIEW_FILTER.match(item) for dialog in window.dialogs for item in dialog["file_types"])
    # A name with no extension (the program name outside Windows) gives no filter: every file is listed.
    assert desktop.window_file_types([("claude", "claude")]) == ()
    assert desktop.window_file_types([("my tool!", "tool.EXE;tool.exe")]) == ("my tool (*.exe)",)


def test_the_folder_dialog_reads_every_answer_shape_of_pywebview():
    window = FakeWindow("title", ORIGIN + "/gui/", None, {})
    pick = desktop.folder_dialog(window, FakeWebview)
    for answer, expected in (((r"C:\A",), r"C:\A"), ([r"C:\B"], r"C:\B"), (r"C:\C", r"C:\C"), ((), None), (None, None),
                             (("",), None)):
        window.answer = answer
        assert pick(title="ignored") == expected, answer
    assert {d["type"] for d in window.dialogs} == {FakeWebview.FileDialog.FOLDER}


@windows_only
def test_ctrl_c_in_the_console_closes_the_window(folder_app, monkeypatch):
    calls: list = []
    monkeypatch.setattr(desktop, "on_windows", lambda: True)
    monkeypatch.setattr(desktop, "_kernel32", lambda: FakeKernel32(calls))
    seen = {}

    def page(window):
        callback, added = calls[0]
        seen.update(added=added, close=callback(2), closed_by_close=window.destroyed,
                    ctrl_c=callback(0), closed_by_ctrl_c=window.destroyed)

    assert _open_window(folder_app, page) == "window"
    assert seen == {"added": True, "close": 0, "closed_by_close": False, "ctrl_c": 1, "closed_by_ctrl_c": True}
    assert [added for _, added in calls] == [True, False]   # the handler is removed when the window is gone


# ---------------------------------------------------------------- the Start-menu shortcut
@pytest.fixture
def shortcut_env(tmp_path, monkeypatch):
    """Windows with the window available, APPDATA and the Python of the environment inside ``tmp_path``."""
    appdata = tmp_path / "appdata"
    appdata.mkdir()
    scripts = tmp_path / "venv" / "Scripts"
    scripts.mkdir(parents=True)
    for name in ("python.exe", "pythonw.exe"):
        (scripts / name).write_bytes(b"placeholder")
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setattr(desktop, "on_windows", lambda: True)
    monkeypatch.setattr(desktop, "_python_executable", lambda: str(scripts / "python.exe"))
    monkeypatch.setattr(desktop, "window_support", lambda: desktop.WindowSupport(FakeWebview, ""))
    written: list[dict] = []

    def write(path, **fields):
        written.append({"path": Path(path), **fields})
        Path(path).write_bytes(b"fake shortcut")

    monkeypatch.setattr(desktop, "_write_shell_link", write)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(home)   # wherever the command runs from, the shortcut starts in the framework folder
    return SimpleNamespace(tmp=tmp_path, appdata=appdata, scripts=scripts, written=written, home=home)


def test_install_shortcut_points_at_pythonw_and_starts_in_the_framework_folder(shortcut_env):
    before = set(shortcut_env.tmp.rglob("*.exe"))
    first = desktop.install_shortcut()
    second = desktop.install_shortcut()
    expected = shortcut_env.appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Multi-Agent.lnk"
    assert (first["status"], second["status"]) == ("created", "updated")
    assert first["path"] == str(expected) and expected.is_file() and str(expected) in first["message"]
    link = shortcut_env.written[0]
    assert link["path"] == expected
    assert link["target"] == str(shortcut_env.scripts / "pythonw.exe")         # no console, no .exe of our own
    assert link["arguments"] == "-m multiagent gui --launcher --desktop" == desktop.SHORTCUT_ARGUMENTS
    working = Path(link["working_dir"])
    assert working == PROJECT_ROOT and (working / "Iniciar.cmd").is_file()     # where Iniciar.cmd runs (cd /d "%~dp0")
    assert working != shortcut_env.home and working != Path.home()
    assert not (shortcut_env.appdata / "npm").is_relative_to(working)          # a CLI in %APPDATA%\npm is not refused
    assert link["icon"] == (str(shortcut_env.scripts / "pythonw.exe"), 0) and link["description"]
    assert set(shortcut_env.tmp.rglob("*.exe")) == before                        # 0 .exe created


def test_remove_shortcut_deletes_only_that_file(shortcut_env):
    desktop.install_shortcut()
    path = Path(desktop.shortcut_path())
    neighbour = path.with_name("Other.lnk")
    neighbour.write_bytes(b"not ours")
    assert desktop.remove_shortcut()["status"] == "removed" and not path.exists()
    assert desktop.remove_shortcut()["status"] == "absent"
    assert neighbour.read_bytes() == b"not ours"
    path.mkdir()
    with pytest.raises(RuntimeError, match="not a shortcut"):
        desktop.remove_shortcut()
    assert path.is_dir()


def test_the_shortcut_needs_windows_the_window_and_pythonw(shortcut_env, monkeypatch):
    monkeypatch.setattr(desktop, "window_support", lambda: desktop.WindowSupport(None, "pywebview_missing"))
    with pytest.raises(RuntimeError) as refused:
        desktop.install_shortcut()
    assert desktop.PYWEBVIEW_REQUIREMENT in str(refused.value) and "not created" in str(refused.value)
    monkeypatch.setattr(desktop, "window_support", lambda: desktop.WindowSupport(FakeWebview, ""))
    (shortcut_env.scripts / "pythonw.exe").unlink()
    with pytest.raises(RuntimeError, match="pythonw.exe"):
        desktop.install_shortcut()
    monkeypatch.setattr(desktop, "on_windows", lambda: False)
    for action in (desktop.install_shortcut, desktop.remove_shortcut):
        with pytest.raises(RuntimeError, match="Windows"):
            action()
    monkeypatch.delenv("APPDATA")
    monkeypatch.setattr(desktop, "on_windows", lambda: True)
    with pytest.raises(RuntimeError, match="APPDATA"):
        desktop.shortcut_path()
    assert shortcut_env.written == [] and not list(shortcut_env.tmp.rglob("*.lnk"))


class FakeComObject:
    """A COM object double: a real vtable of ctypes callbacks, so the code under test calls it as it calls Windows."""

    def __init__(self, slots: int, callbacks: dict):
        proto = ctypes.WINFUNCTYPE
        self._unused = proto(ctypes.c_long, ctypes.c_void_p)(lambda this: -2147467259)   # E_FAIL for any other slot
        self._callbacks = callbacks
        self._vtable = (ctypes.c_void_p * slots)()
        for index in range(slots):
            self._vtable[index] = ctypes.cast(callbacks.get(index, self._unused), ctypes.c_void_p).value
        self._object = ctypes.c_void_p(ctypes.addressof(self._vtable))

    @property
    def address(self) -> int:
        return ctypes.addressof(self._object)


def _shell_link_doubles(calls: list):
    from ctypes import wintypes

    proto = ctypes.WINFUNCTYPE
    text = proto(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)

    def setter(name):
        return text(lambda this, value: calls.append((name, value)) or 0)

    def save(this, path, remember):
        calls.append(("save", path, bool(remember)))
        Path(path).write_bytes(b"fake shortcut")
        return 0

    persist = FakeComObject(9, {
        2: proto(wintypes.ULONG, ctypes.c_void_p)(lambda this: calls.append(("release", "persist")) or 0),
        6: proto(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.BOOL)(save),
    })

    def query(this, riid, out):
        calls.append(("query", str(uuid.UUID(bytes_le=ctypes.string_at(riid, 16))).upper()))
        out[0] = persist.address
        return 0

    link = FakeComObject(21, {
        0: proto(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(query),
        2: proto(wintypes.ULONG, ctypes.c_void_p)(lambda this: calls.append(("release", "link")) or 0),
        7: setter("description"), 9: setter("working_dir"), 11: setter("arguments"), 20: setter("path"),
        17: proto(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_int)(
            lambda this, path, index: calls.append(("icon", path, index)) or 0),
    })

    class FakeOle32:
        def CoInitializeEx(self, reserved, flags):
            calls.append(("init", flags))
            return 0

        def CoCreateInstance(self, clsid, outer, context, iid, out):
            calls.append(("create", str(uuid.UUID(bytes_le=bytes(clsid._obj))).upper(),
                          str(uuid.UUID(bytes_le=bytes(iid._obj))).upper()))
            out._obj.value = link.address
            return 0

        def CoUninitialize(self):
            calls.append(("uninit",))

    return FakeOle32(), (link, persist)


@windows_only
def test_the_shortcut_is_written_through_the_shell_link_com_objects(tmp_path, monkeypatch):
    calls: list = []
    ole32, keep_alive = _shell_link_doubles(calls)
    monkeypatch.setattr(desktop, "_ole32", lambda: ole32)
    target = tmp_path / "Programs" / "Multi-Agent.lnk"
    target.parent.mkdir()
    desktop._write_shell_link(target, target=r"C:\Env\Scripts\pythonw.exe", arguments=desktop.SHORTCUT_ARGUMENTS,
                              working_dir=r"C:\Framework", icon=(r"C:\Env\Scripts\pythonw.exe", 0),
                              description="Multi-Agent Framework")
    assert calls[0][0] == "init" and calls[-1] == ("uninit",)
    assert calls[1] == ("create", "00021401-0000-0000-C000-000000000046", "000214F9-0000-0000-C000-000000000046")
    assert ("path", r"C:\Env\Scripts\pythonw.exe") in calls and ("arguments", desktop.SHORTCUT_ARGUMENTS) in calls
    assert ("working_dir", r"C:\Framework") in calls and ("icon", r"C:\Env\Scripts\pythonw.exe", 0) in calls
    assert ("query", "0000010B-0000-0000-C000-000000000046") in calls
    assert ("save", str(target), True) in calls and target.read_bytes() == b"fake shortcut"
    assert ("release", "persist") in calls and ("release", "link") in calls
    assert not list(tmp_path.rglob("*.exe"))


@windows_only
def test_a_refused_com_call_stops_the_shortcut_with_its_code(tmp_path, monkeypatch):
    calls: list = []
    ole32, keep_alive = _shell_link_doubles(calls)
    ole32.CoCreateInstance = lambda *args: -2147221164   # REGDB_E_CLASSNOTREG
    monkeypatch.setattr(desktop, "_ole32", lambda: ole32)
    with pytest.raises(RuntimeError, match="0x80040154"):
        desktop._write_shell_link(tmp_path / "x.lnk", target="t", arguments="a", working_dir="w", icon=("t", 0),
                                  description="d")
    assert calls[-1] == ("uninit",) and not (tmp_path / "x.lnk").exists()


# ---------------------------------------------------------------- no console (the shortcut starts pythonw.exe)
def test_without_a_console_a_refused_start_is_shown_in_a_message_box(desktop_env, monkeypatch):
    shown, sinks = [], []
    monkeypatch.setattr(desktop, "without_console", lambda: True)
    monkeypatch.setattr(desktop, "give_streams_a_sink", lambda: sinks.append(1))
    monkeypatch.setattr(desktop, "_message_box", lambda text, title: shown.append((text, title)))
    with pytest.raises(SystemExit):
        gui_main.main(["--launcher", "--desktop"])
    assert sinks == [1] and len(shown) == 1
    text, title = shown[0]
    assert text.startswith("ERROR: ") and desktop.PYWEBVIEW_REQUIREMENT in text and title == "Multi-Agent Framework"


def test_with_a_console_nothing_pops_up(desktop_env, monkeypatch):
    monkeypatch.setattr(desktop, "without_console", lambda: False)
    with pytest.raises(SystemExit):
        gui_main.main(["--desktop"])            # the autouse double fails the test if a message box is asked for


def test_missing_streams_get_a_sink_and_present_ones_are_kept(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    kept = sys.stderr
    assert desktop.without_console()
    desktop.give_streams_a_sink()
    try:
        assert sys.stdout is not None and sys.stderr is kept
        print("goes nowhere")
    finally:
        sys.stdout.close()


# ---------------------------------------------------------------- the extra, its licenses and the probe
def test_the_desktop_extra_is_the_only_new_dependency_and_is_documented():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["optional-dependencies"]["desktop"] == [desktop.PYWEBVIEW_REQUIREMENT] == ["pywebview==6.2.1"]
    assert not any("webview" in item for item in project["dependencies"])
    assert "webview" not in (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    for name in ("NOTICE", "docs/LICENSING.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        for fact in ("pywebview 6.2.1", "BSD-3-Clause", "pythonnet 3.2.1", "clr_loader 0.3.1", "proxy_tools 0.1.0",
                     "bottle 0.13.5", "cffi", "MIT-0", "pycparser", "typing_extensions", "PSF-2.0", "WebView2"):
            assert fact in text, (name, fact)


RUNTIME_KEY = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
NET_FRAMEWORK = ("HKEY_LOCAL_MACHINE", r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full")


def test_webview2_is_read_from_the_registry_without_writing_it():
    asked = []

    def reader(builds):
        def read(hive, key, name):
            asked.append((hive, key, name))
            return builds.get((hive, key))
        return read

    machine = ("HKEY_LOCAL_MACHINE", "SOFTWARE\\WOW6432Node\\" + RUNTIME_KEY)
    net = {NET_FRAMEWORK: "533320"}
    assert desktop.webview2_build(reader({**net, machine: "143.0.3650.80"}), machine="AMD64") == "143.0.3650.80"
    assert {name for _, _, name in asked} == {"pv", "Release"} and {hive for hive, _, _ in asked} <= {
        "HKEY_CURRENT_USER", "HKEY_LOCAL_MACHINE"}
    assert desktop.webview2_build(reader(net), machine="AMD64") is None
    assert desktop.webview2_build(reader({**net, machine: "0.0.0.0"}), machine="AMD64") is None
    assert desktop.webview2_build(reader({**net, machine: "100.0.1185.36"}), machine="AMD64") is None   # too old
    assert desktop.webview2_build(reader({**net, machine: "not a build"}), machine="AMD64") is None
    assert desktop.webview2_build(reader({**net, machine: "105.0.1343.21"}), machine="AMD64") is None   # the edge
    assert desktop.webview2_build(reader({**net, machine: "105.0.1343.22"}), machine="AMD64") == "105.0.1343.22"


def test_the_probe_counts_only_a_runtime_pywebview_itself_would_use():
    """pywebview 6.2.1 uses the obsolete mshtml whenever its own check (``winforms._is_chromium``) fails, whatever
    ``gui=`` says. So the probe reads only the keys that check reads and asks for the same .NET Framework 4.6.2."""
    def reader(values):
        return lambda hive, key, name: values.get((hive, key))

    build = "143.0.3650.80"
    net = {NET_FRAMEWORK: "533320"}
    user = ("HKEY_CURRENT_USER", "Software\\" + RUNTIME_KEY)
    wow = ("HKEY_LOCAL_MACHINE", "SOFTWARE\\WOW6432Node\\" + RUNTIME_KEY)
    plain = ("HKEY_LOCAL_MACHINE", "SOFTWARE\\" + RUNTIME_KEY)
    # 64-bit Windows (x64 or Arm): the machine-wide runtime counts in the 32-bit view only, where pywebview looks.
    assert desktop.webview2_build(reader({**net, wow: build}), machine="AMD64") == build
    assert desktop.webview2_build(reader({**net, plain: build}), machine="AMD64") is None
    assert desktop.webview2_build(reader({**net, plain: build}), machine="ARM64") is None
    assert desktop.webview2_build(reader({**net, user: build}), machine="ARM64") == build
    # 32-bit Windows has no WOW6432Node.
    assert desktop.webview2_build(reader({**net, plain: build}), machine="x86") == build
    assert desktop.webview2_build(reader({**net, wow: build}), machine="x86") is None
    # Without .NET Framework 4.6.2 (release 394802) pywebview would not use WebView2 either.
    for release in (None, "394801", "not a number"):
        assert desktop.webview2_build(reader({NET_FRAMEWORK: release, wow: build}), machine="AMD64") is None, release
    assert desktop.webview2_build(reader({NET_FRAMEWORK: "394802", wow: build}), machine="AMD64") == build


def test_window_support_names_what_is_missing(monkeypatch):
    monkeypatch.setattr(desktop, "on_windows", lambda: True)
    monkeypatch.setattr(desktop, "webview2_build", lambda read=None: "143.0.3650.80")
    assert desktop.window_support().reason == "pywebview_missing"                 # the autouse double: not installed
    monkeypatch.setattr(desktop, "load_webview", lambda: SimpleNamespace())       # an old pywebview without FileDialog
    assert desktop.window_support().reason == "pywebview_missing"
    monkeypatch.setattr(desktop, "load_webview", lambda: FakeWebview)
    support = desktop.window_support()
    assert support.available and support.webview is FakeWebview and support.reason == ""
    monkeypatch.setattr(desktop, "webview2_build", lambda read=None: None)
    assert desktop.window_support().reason == "webview2_missing"
    monkeypatch.setattr(desktop, "on_windows", lambda: False)
    assert desktop.window_support().reason == "not_windows"


# ---------------------------------------------------------------- the page: auth.js and desktop-bridge.js
SCENE = r"""
const target = new EventTarget();
globalThis.addEventListener = target.addEventListener.bind(target);
globalThis.removeEventListener = target.removeEventListener.bind(target);
globalThis.dispatchEvent = target.dispatchEvent.bind(target);
globalThis.window = globalThis;
const store = new Map(__STORED__);
globalThis.sessionStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k) };
globalThis.location = { hash: __HASH__, pathname: "/gui/", search: "" };
const replaced = [];
// As in a browser, replacing the address with pathname + search drops the fragment.
globalThis.history = { replaceState: (...args) => { replaced.push(args); globalThis.location.hash = ""; } };
const posted = [];
globalThis.fetch = async (path, init) => {
  posted.push({ path, method: init.method, body: JSON.parse(init.body), auth: init.headers.Authorization,
    credentials: init.credentials });
  return { ok: true, json: async () => ({ active: true }) };
};
let asked = 0;
if (__WEBVIEW__) globalThis.chrome = { webview: {} };
setTimeout(() => {
  if (!__WEBVIEW__) return;
  globalThis.pywebview = { api: { consume_bootstrap: async () => (asked++ === 0 ? { token: "tok-window", approval: "code-window" } : null) } };
  globalThis.dispatchEvent(new Event("pywebviewready"));
}, 30);
const auth = await import(__AUTH__);
const first = auth.loadToken();
const second = auth.loadToken();
await new Promise((resolve) => setTimeout(resolve, 60));
console.log(JSON.stringify({ first, second, asked, posted, replaced: replaced.length,
  stored: store.has("multiagent.gui.token") ? store.get("multiagent.gui.token") : null }));
"""


def run_scene(*, webview: bool, hash_: str = "", stored: dict | None = None) -> dict:
    script = (SCENE.replace("__STORED__", json.dumps(list((stored or {}).items())))
              .replace("__HASH__", json.dumps(hash_)).replace("__WEBVIEW__", "true" if webview else "false")
              .replace("__AUTH__", json.dumps((JS / "auth.js").as_uri())))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_the_page_in_the_window_takes_its_token_from_the_bridge_once():
    out = run_scene(webview=True)
    assert out["first"] == out["second"] == "tok-window" and out["asked"] == 1
    assert out["stored"] == "tok-window" and out["replaced"] == 0      # nothing in the address to clean
    assert out["posted"] == [{"path": "/gui/api/approvals/session", "method": "POST", "body": {"code": "code-window"},
                              "auth": "Bearer tok-window", "credentials": "same-origin"}]


@needs_node
def test_a_reload_in_the_window_keeps_its_token_and_never_asks_again():
    out = run_scene(webview=True, stored={"multiagent.gui.token": "tok-kept"})
    assert out["first"] == "tok-kept" and out["asked"] == 0 and out["posted"] == []


@needs_node
def test_a_browser_tab_keeps_its_start_link_and_never_asks_a_bridge():
    out = run_scene(webview=False, hash_="#token=tok-link&approval=code-link")
    assert out["first"] == "tok-link" and out["second"] == "tok-link" and out["asked"] == 0
    assert out["replaced"] == 1 and out["stored"] == "tok-link"
    assert [(item["path"], item["body"]) for item in out["posted"]] == [("/gui/api/approvals/session",
                                                                          {"code": "code-link"})]
    assert run_scene(webview=False)["first"] == ""        # no link, nothing kept, no window: the page asks for the link


@needs_node
def test_the_bridge_waits_a_bounded_time_and_ignores_bad_answers():
    script = r"""
const bridge = await import(__BRIDGE__);
const scope = new EventTarget();
scope.chrome = { webview: {} };
const started = Date.now();
const none = await bridge.takeWindowBootstrap(scope, 40);
const waited = Date.now() - started;
const api = (answer) => ({ pywebview: { api: { consume_bootstrap: answer } } });
console.log(JSON.stringify({
  none, waited, tab: await bridge.takeWindowBootstrap({ chrome: {} }, 40), inTab: bridge.inAppWindow({ chrome: {} }),
  noToken: await bridge.takeWindowBootstrap(api(async () => ({ approval: "x" })), 40),
  thrown: await bridge.takeWindowBootstrap(api(async () => { throw new Error("gone"); }), 40),
  good: await bridge.takeWindowBootstrap(api(async () => ({ token: "t", approval: 7 })), 40),
  wait: bridge.BRIDGE_WAIT_MS,
}));
""".replace("__BRIDGE__", json.dumps((JS / "desktop-bridge.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert out["none"] is None and out["waited"] >= 35 and out["tab"] is None and out["inTab"] is False
    assert out["noToken"] is None and out["thrown"] is None and out["good"] == {"token": "t", "approval": ""}
    assert 1000 <= out["wait"] <= 15000


@needs_node
def test_a_failed_exchange_in_the_window_reports_once_the_page_modules_are_ready():
    """auth.js and i18n.js sit in one import cycle. main.js imports auth.js first, but a page that enters the cycle at
    i18n.js must not have auth.js call t() before i18n.js has run."""
    script = r"""
const target = new EventTarget();
globalThis.addEventListener = target.addEventListener.bind(target);
globalThis.removeEventListener = target.removeEventListener.bind(target);
globalThis.dispatchEvent = target.dispatchEvent.bind(target);
globalThis.window = globalThis;
const store = new Map();
globalThis.sessionStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k) };
globalThis.location = { hash: "", pathname: "/gui/", search: "" };
globalThis.history = { replaceState: () => {} };
globalThis.fetch = async () => { throw new TypeError("network down"); };
globalThis.chrome = { webview: {} };
globalThis.pywebview = { api: { consume_bootstrap: async () => ({ token: "tok-window", approval: "code-window" }) } };
const problems = [];
process.on("unhandledRejection", (reason) => problems.push(String(reason)));
const reported = [];
globalThis.addEventListener("approval-session-error", (event) => reported.push(event.detail));
await import(__I18N__);
const auth = await import(__AUTH__);
await new Promise((resolve) => setTimeout(resolve, 80));
console.log(JSON.stringify({ problems, reported, token: auth.loadToken(), error: auth.getApprovalSessionError() }));
""".replace("__I18N__", json.dumps((JS / "i18n.js").as_uri())).replace("__AUTH__", json.dumps((JS / "auth.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert out["problems"] == [] and out["token"] == "tok-window"
    assert len(out["reported"]) == 1 and out["reported"][0] and out["error"] == out["reported"][0]


def test_the_bridge_module_injects_no_markup_and_keeps_no_token_in_the_address():
    bridge = (JS / "desktop-bridge.js").read_text(encoding="utf-8")
    auth = (JS / "auth.js").read_text(encoding="utf-8")
    for source in (bridge, auth):
        assert "innerHTML" not in source and "dangerouslySetInnerHTML" not in source and "style=" not in source
        assert "eval(" not in source and "localStorage" not in source
    assert "location" not in bridge and "fetch(" not in bridge                  # the bridge only asks the window
    assert 'from "./desktop-bridge.js"' in auth and "consume_bootstrap" in bridge
    assert bridge.startswith("// Copyright 2026 Ricardoallexis and contributors\n// SPDX-License-Identifier: Apache-2.0")
