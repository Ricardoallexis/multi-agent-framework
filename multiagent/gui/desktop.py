# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""APP-T01: the GUI in a window of its own, and an opt-in Start-menu shortcut that opens it.

The window is pywebview (the optional extra ``[desktop]``) on Edge WebView2, showing the same local server and the same
GUI as the browser tab. Three things differ from the tab:

- the start-up token and approvals code never travel in the address: the page takes them once from :class:`Bridge`
  (``consume_bootstrap``), which answers only the GUI's own origin, and only the first time;
- the folder and program dialogs are plugged in behind the same ``desktop_picker`` contract the server dialog uses: an
  empty request body, no path from the page, ``cancelled`` on cancel. They open as the COM dialog with a topmost owner
  (in front, at once); the window's own ``create_file_dialog`` is only the fallback when that dialog cannot open (GUI5-T47);
- closing the window stops the server.

Without pywebview, WebView2 or Windows the GUI opens in the browser as before (``--desktop`` makes that an error instead).
pywebview is never asked to pick its engine: it is told ``edgechromium``, and a missing WebView2 means the browser, never
the obsolete ``mshtml``. The shortcut points at the environment's ``pythonw.exe``: no executable of our own, no registry
or ``PATH`` change.
"""
from __future__ import annotations

import contextlib
import ctypes
import os
import platform
import re
import sys
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..config import PROJECT_ROOT
from ..services.errors import ServiceError
from . import desktop_picker

PYWEBVIEW_REQUIREMENT = "pywebview==6.2.1"   # the [desktop] extra of pyproject.toml (a test keeps both the same)
WINDOW_GUI = "edgechromium"                  # Edge WebView2; never mshtml
WINDOW_TITLE = "Multi-Agent Framework"
WINDOW_SIZE = (1280, 820)
WINDOW_MIN_SIZE = (375, 560)                 # the narrowest width the GUI is tested at
OPEN_WITH = ("auto", "window", "browser")
SERVER_START_SECONDS = 20.0
SHORTCUT_FILE = "Multi-Agent.lnk"
SHORTCUT_ARGUMENTS = "-m multiagent gui --launcher --desktop"
SHORTCUT_DESCRIPTION = "Multi-Agent Framework: the local GUI in a window of its own"
WEBVIEW2_DOWNLOAD = "https://developer.microsoft.com/microsoft-edge/webview2/"
WEBVIEW2_MIN_BUILD = (105, 0, 1343, 22)      # an older runtime counts as missing, so the window never runs on it
# pywebview 6.2.1 uses WebView2 only when its own check passes (winforms._is_chromium) and otherwise falls back to the
# obsolete mshtml, whatever gui= says. So the probe reads only the keys that check reads and asks for the same .NET.
_WEBVIEW2_CLIENT = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"   # the Evergreen WebView2 Runtime, as Microsoft registers it
_WEBVIEW2_USER_KEY = ("HKEY_CURRENT_USER", rf"Software\Microsoft\EdgeUpdate\Clients\{_WEBVIEW2_CLIENT}")
_WEBVIEW2_MACHINE_KEY = rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{_WEBVIEW2_CLIENT}"    # 64-bit Windows
_WEBVIEW2_MACHINE_KEY_X86 = rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{_WEBVIEW2_CLIENT}"            # 32-bit Windows
_NET_FRAMEWORK_KEY = ("HKEY_LOCAL_MACHINE", r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full")
NET_FRAMEWORK_MIN_RELEASE = 394802           # .NET Framework 4.6.2

_CTRL_C_EVENT = 0
_CTRL_BREAK_EVENT = 1
_MB_OK_ICONERROR_FOREGROUND = 0x00000010 | 0x00010000
_COINIT_APARTMENTTHREADED = 0x2
_CLSCTX_INPROC_SERVER = 0x1
_S_OK, _S_FALSE, _RPC_E_CHANGED_MODE = 0x0, 0x1, 0x80010106
_CLSID_SHELL_LINK = "{00021401-0000-0000-C000-000000000046}"
_IID_ISHELL_LINK_W = "{000214F9-0000-0000-C000-000000000046}"
_IID_IPERSIST_FILE = "{0000010B-0000-0000-C000-000000000046}"
# Slots of the vtables used (IUnknown takes 0-2): IShellLinkW and IPersistFile, in the order of ShObjIdl.h / ObjIdl.h.
_LINK_QUERY, _LINK_RELEASE, _LINK_DESCRIPTION, _LINK_WORKING_DIR, _LINK_ARGUMENTS, _LINK_ICON, _LINK_PATH = 0, 2, 7, 9, 11, 17, 20
_PERSIST_RELEASE, _PERSIST_SAVE = 2, 6


# ---------------------------------------------------------------- can the window open here?
def on_windows() -> bool:
    return sys.platform == "win32"


def load_webview() -> Any:
    """The pywebview module (a function, so tests put ``FakeWebview`` in its place)."""
    import webview  # the optional extra [desktop]

    return webview


def _read_registry_value(hive: str, key: str, name: str) -> str | None:
    """One value of the registry, read only; ``None`` when it is not there."""
    import winreg

    try:
        with winreg.OpenKey(getattr(winreg, hive), key, 0, winreg.KEY_READ) as handle:
            value, _ = winreg.QueryValueEx(handle, name)
    except OSError:
        return None
    return str(value) if value else None


def _build(text: str) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in text.strip().split("."))
    except ValueError:
        return ()


def _webview2_keys(machine: str) -> tuple[tuple[str, str], ...]:
    """This user's key, then the machine's: in the 32-bit view (WOW6432Node) unless Windows itself is 32-bit."""
    return (_WEBVIEW2_USER_KEY,
            ("HKEY_LOCAL_MACHINE", _WEBVIEW2_MACHINE_KEY_X86 if machine == "x86" else _WEBVIEW2_MACHINE_KEY))


def webview2_build(read: Callable[[str, str, str], str | None] | None = None,
                   machine: str | None = None) -> str | None:
    """The build of the Edge WebView2 Runtime pywebview will use (this user's or machine-wide), or ``None``.

    ``None`` as well without .NET Framework 4.6.2, where pywebview does not use WebView2 either. ``machine`` is
    ``platform.machine()``, as pywebview reads it."""
    read = read or _read_registry_value
    try:
        release = int(read(*_NET_FRAMEWORK_KEY, "Release") or 0)
    except ValueError:
        release = 0
    if release < NET_FRAMEWORK_MIN_RELEASE:
        return None
    for hive, key in _webview2_keys(platform.machine() if machine is None else machine):
        build = read(hive, key, "pv")
        if build and _build(build) >= WEBVIEW2_MIN_BUILD:
            return build
    return None


@dataclass(frozen=True)
class WindowSupport:
    webview: Any            # the pywebview module when the window can open, else None
    reason: str             # "" when it can; else not_windows, pywebview_missing or webview2_missing

    @property
    def available(self) -> bool:
        return self.webview is not None


def window_support() -> WindowSupport:
    """Whether the window can open here, looked at without opening anything."""
    if not on_windows():
        return WindowSupport(None, "not_windows")
    try:
        module = load_webview()
    except Exception:  # noqa: BLE001 - not installed, or an install that cannot load: the browser instead
        return WindowSupport(None, "pywebview_missing")
    if not hasattr(module, "FileDialog"):   # an older pywebview, without the dialog types this module uses
        return WindowSupport(None, "pywebview_missing")
    if webview2_build() is None:
        return WindowSupport(None, "webview2_missing")
    return WindowSupport(module, "")


def _cause(reason: str, detail: str = "") -> str:
    if reason == "not_windows":
        return "The app window is available on Windows only for now."
    if reason == "pywebview_missing":
        return (f"The app window needs the optional package {PYWEBVIEW_REQUIREMENT}. Install it with: "
                f'"{_python_executable()}" -m pip install "{PYWEBVIEW_REQUIREMENT}"')
    if reason == "webview2_missing":
        return ("The app window needs the Microsoft Edge WebView2 Runtime (and .NET Framework 4.6.2 or newer), which is "
                f"missing or too old on this computer. Install it from {WEBVIEW2_DOWNLOAD}")
    return f"The app window could not start: {detail or 'unknown error'}."


def fallback_message(reason: str, detail: str = "") -> str:
    return f"{_cause(reason, detail)} Opening the browser instead."


def strict_message(reason: str, detail: str = "") -> str:
    return f"{_cause(reason, detail)} Without --desktop (or with --browser) the GUI opens in the browser."


# ---------------------------------------------------------------- the bridge the page talks to
class Bridge:
    """The window's ``js_api``: the page takes its start-up token and approvals code here, once.

    pywebview hands every public attribute of this object to the page, so it has exactly one public method; the window it
    belongs to is set on ``_window`` once the window exists. The answer goes only to the GUI's own address (scheme, host
    and port of the local server, path under ``/gui/``); any other page in the window gets nothing.
    """

    def __init__(self, *, token: str, approval: str, origin: str):
        self._lock = threading.Lock()
        self._bootstrap: dict[str, str] | None = {"token": token, "approval": approval}
        self._origin = origin.lower()
        self._window: Any = None

    def _from_the_gui(self) -> bool:
        try:
            address = self._window.get_current_url() if self._window is not None else None
            parts = urlsplit(address) if isinstance(address, str) else None
        except Exception:  # noqa: BLE001 - a window that cannot say where it is, or an address that does not parse
            return False
        if parts is None:
            return False
        return f"{parts.scheme}://{parts.netloc}".lower() == self._origin and parts.path.startswith("/gui/")

    def consume_bootstrap(self) -> dict[str, str] | None:
        with self._lock:      # one answer, whichever thread asks first; once it is gone the window is not even asked
            if self._bootstrap is None or not self._from_the_gui():
                return None
            bootstrap, self._bootstrap = self._bootstrap, None
        return bootstrap


# ---------------------------------------------------------------- the window's dialogs, behind desktop_picker
def _first_path(answer: Any) -> str | None:
    """pywebview answers a tuple (or list) of paths, or ``None`` when the person cancels."""
    if isinstance(answer, (list, tuple)):
        answer = answer[0] if answer else None
    if isinstance(answer, os.PathLike):
        answer = os.fspath(answer)
    return answer if isinstance(answer, str) and answer else None


def window_file_types(filters: Iterable[tuple[str, str]]) -> tuple[str, ...]:
    """``desktop_picker`` filters as pywebview accepts them: ``"Name (*.ext;*.ext)"``, by extension only.

    The server still checks the exact file name of the chosen program, so a filter by extension loses nothing."""
    result = []
    for name, spec in filters:
        patterns: list[str] = []
        for item in str(spec).split(";"):
            suffix = Path(item.strip()).suffix.lower()
            if re.fullmatch(r"\.\w+", suffix) and "*" + suffix not in patterns:
                patterns.append("*" + suffix)
        if patterns:
            label = " ".join(re.findall(r"\w+", str(name))) or "Programs"
            result.append(f"{label} ({';'.join(patterns)})")
    return tuple(result)


def folder_dialog(window: Any, webview: Any) -> Callable[..., str | None]:
    """The window's folder dialog as a ``desktop_picker`` folder backend (the window's dialog has no title)."""
    def pick(title: str = "") -> str | None:
        return _first_path(window.create_file_dialog(webview.FileDialog.FOLDER, allow_multiple=False))
    return pick


def file_dialog(window: Any, webview: Any) -> Callable[..., str | None]:
    """The window's file dialog as a ``desktop_picker`` file backend: one existing file, filtered when it can be."""
    def pick(title: str = "", filters: Sequence[tuple[str, str]] = ()) -> str | None:
        return _first_path(window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                                     file_types=window_file_types(filters)))
    return pick


_WINDOW_OPEN = False


@contextlib.contextmanager
def _window_in_front(window: Any):
    """Put the app window above the others while its own dialog is open and give it back after (best effort)."""
    previous = False
    try:
        previous = bool(getattr(window, "on_top", False))
        window.on_top = True
    except Exception:  # noqa: BLE001 - the dialog still opens, only maybe behind
        pass
    try:
        yield
    finally:
        try:
            window.on_top = previous
        except Exception:  # noqa: BLE001
            pass


def in_front(native: Callable[..., str | None], window_backend: Callable[..., str | None],
             window: Any = None) -> Callable[..., str | None]:
    """A dialog backend that asks ``native`` first and the window's own dialog only when ``native`` cannot open (GUI5-T47).

    ``native`` is the ``desktop_picker`` COM dialog: it runs on a thread of its own with a hidden topmost owner brought to
    the front, and never opens with no owner (``set_require_owner``). When it cannot open, the window's dialog
    (``create_file_dialog``) is the fallback, and the window is put on top while it is open. Once the window is closing,
    nothing falls back: the answer is «cancelled»."""
    def pick(**given: Any) -> str | None:
        try:
            return native(**given)
        except ServiceError as exc:
            if exc.details.get("reason") != "desktop_dialog_unavailable":
                raise
            if not _WINDOW_OPEN:
                return None
            with _window_in_front(window):
                return window_backend(**given)
    return pick


def install_dialog_backends(window: Any, webview: Any) -> None:
    """Plug the window's folder and program dialogs behind ``desktop_picker``, the dialog in front first."""
    global _WINDOW_OPEN
    _WINDOW_OPEN = True
    desktop_picker.allow_dialogs()
    desktop_picker.set_require_owner(True)
    desktop_picker.set_folder_backend(in_front(desktop_picker.folder_picker, folder_dialog(window, webview), window))
    desktop_picker.set_file_backend(in_front(desktop_picker.file_picker, file_dialog(window, webview), window))


def remove_dialog_backends() -> None:
    """The window is closing: no new dialog, and a dialog open right now is closed with its owner."""
    global _WINDOW_OPEN
    _WINDOW_OPEN = False
    desktop_picker.set_folder_backend(None)    # no dialog of a window that is gone
    desktop_picker.set_file_backend(None)
    desktop_picker.set_require_owner(False)
    desktop_picker.close_active_dialogs()


# ---------------------------------------------------------------- the server on its own thread, the window on main
class ServerThread:
    """The local server on a thread of its own, so the window can have the main thread (pywebview needs it there)."""

    def __init__(self, app: Any, *, host: str, port: int):
        import uvicorn

        from .events import reset_shutdown

        reset_shutdown()
        config = uvicorn.Config(app, host=host, port=port, log_level="warning", timeout_graceful_shutdown=3)
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, name="gui-server", daemon=True)
        self._thread.start()

    def wait_started(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._server.started:
                return True
            if not self._thread.is_alive():
                return False
            self._thread.join(0.05)
        return bool(self._server.started)

    def wait_closed(self) -> None:
        """Serve until the server ends or the person presses Ctrl+C (the browser fallback after a failed window)."""
        try:
            while self._thread.is_alive():
                self._thread.join(0.5)
        except KeyboardInterrupt:
            pass

    def stop(self, timeout: float = 5.0) -> None:
        """End the open streams at once, then the server (it waits at most 3 s for the rest)."""
        from .events import request_shutdown

        request_shutdown()
        self._server.should_exit = True
        self._thread.join(timeout)


def _kernel32() -> Any:
    """``kernel32`` with the console call the window needs (a function, so tests put a double in its place)."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.SetConsoleCtrlHandler.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD), wintypes.BOOL]
    kernel32.SetConsoleCtrlHandler.restype = wintypes.BOOL
    return kernel32


@contextlib.contextmanager
def _ctrl_c_closes(window: Any):
    """While the window is open, Ctrl+C in the console closes it (and so stops the server).

    pywebview holds the main thread in the window's message loop, where Python would never see the KeyboardInterrupt."""
    registered: tuple[Any, Any] | None = None
    if on_windows():
        try:
            kernel32 = _kernel32()

            def on_event(event: int) -> bool:
                if event not in (_CTRL_C_EVENT, _CTRL_BREAK_EVENT):
                    return False          # closing the console or logging off: Windows' own handling
                try:
                    window.destroy()
                except Exception:  # noqa: BLE001 - the window is already going
                    pass
                return True

            callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)(on_event)
            if kernel32.SetConsoleCtrlHandler(callback, True):
                registered = (kernel32, callback)
        except Exception:  # noqa: BLE001 - no handler: closing the window still stops everything
            registered = None
    try:
        yield
    finally:
        if registered is not None:
            try:
                registered[0].SetConsoleCtrlHandler(registered[1], False)
            except Exception:  # noqa: BLE001 - the process is ending anyway
                pass


def run_window(app: Any, *, host: str, port: int, base_url: str, token: str, approval: str, webview: Any,
               storage_dir: Path, browser_url: str, strict: bool = False,
               open_browser: Callable[[str], None] | None = None) -> str:
    """Serve ``app`` and show ``base_url`` (no token in it) in the window until the person closes it.

    Returns ``"window"``. When pywebview fails to start the window, the running server goes on with the browser
    (``"browser_fallback"``), unless ``strict`` (``--desktop``): then it is stopped and the failure raised."""
    parts = urlsplit(base_url)
    server = ServerThread(app, host=host, port=port)
    try:
        if not server.wait_started(SERVER_START_SECONDS):
            raise RuntimeError("The local server did not start; nothing was opened.")
        failure: BaseException | None = None
        try:
            bridge = Bridge(token=token, approval=approval, origin=f"{parts.scheme}://{parts.netloc}")
            window = webview.create_window(WINDOW_TITLE, base_url, js_api=bridge, width=WINDOW_SIZE[0],
                                           height=WINDOW_SIZE[1], min_size=WINDOW_MIN_SIZE, text_select=True)
            bridge._window = window
            install_dialog_backends(window, webview)
            with _ctrl_c_closes(window):
                # private_mode=False keeps the GUI's own choices (language, panels) between windows, in local_dir;
                # the token lives in sessionStorage only and is gone when the window closes.
                webview.start(gui=WINDOW_GUI, private_mode=False, storage_path=str(storage_dir))
        except KeyboardInterrupt:
            pass
        except Exception as exc:  # noqa: BLE001 - any failure of the window: the browser, or the error with --desktop
            failure = exc
        finally:
            remove_dialog_backends()
        if failure is None:
            return "window"
        detail = str(failure) or type(failure).__name__
        if strict:
            raise RuntimeError(strict_message("start_failed", detail)) from None
        desktop_picker.allow_dialogs()     # no window closes now: the browser's folder and program pickers work as before
        print(fallback_message("start_failed", detail))
        if open_browser is not None:
            open_browser(browser_url)
        print("Press Ctrl+C to stop.")
        server.wait_closed()
        return "browser_fallback"
    finally:
        server.stop()


# ---------------------------------------------------------------- no console: pythonw.exe from the shortcut
def without_console() -> bool:
    """True under ``pythonw.exe`` (the shortcut): there is no console to print to."""
    return sys.stdout is None or sys.stderr is None


def give_streams_a_sink() -> None:
    """Point the missing standard streams at the null device, so printing and the server's log never fail."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))   # noqa: SIM115 - lives as long as the process


def _message_box(text: str, title: str) -> None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    user32.MessageBoxW.restype = ctypes.c_int
    user32.MessageBoxW(None, text, title, _MB_OK_ICONERROR_FOREGROUND)


def show_error(message: str) -> None:
    """Show a refused start where the person can read it when there is no console (Windows only)."""
    if not on_windows():
        return
    try:
        _message_box(message, WINDOW_TITLE)
    except Exception:  # noqa: BLE001 - nothing else can be shown
        pass


# ---------------------------------------------------------------- the Start-menu shortcut
def _python_executable() -> str:
    return sys.executable


def shortcut_path() -> Path:
    """``%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Multi-Agent.lnk`` (this user's Start menu)."""
    appdata = os.environ.get("APPDATA", "")
    if not appdata or not Path(appdata).is_absolute():
        raise RuntimeError("APPDATA is not set, so the Start menu folder cannot be found.")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / SHORTCUT_FILE


def _require_windows() -> None:
    if not on_windows():
        raise RuntimeError("The Start menu shortcut exists on Windows only.")


def install_shortcut() -> dict[str, str]:
    """Create (or update) the Start-menu shortcut: ``pythonw.exe -m multiagent gui --launcher --desktop``.

    It starts in the framework folder, as ``Iniciar.cmd`` does (never in the person's home folder). Only when the window
    can open here: the shortcut has no console, so a browser tab would leave a server nobody can see running."""
    _require_windows()
    support = window_support()
    if not support.available:
        raise RuntimeError(f"{_cause(support.reason)} The shortcut opens the GUI in that window, so it was not created.")
    python = Path(_python_executable())
    pythonw = python.with_name("pythonw.exe")
    if not pythonw.is_file():
        raise RuntimeError(f"pythonw.exe was not found next to {python}; the shortcut needs it to start without a console.")
    path = shortcut_path()
    existed = path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_shell_link(path, target=str(pythonw), arguments=SHORTCUT_ARGUMENTS, working_dir=str(PROJECT_ROOT),
                      icon=(str(pythonw), 0), description=SHORTCUT_DESCRIPTION)
    status = "updated" if existed else "created"
    return {"status": status, "path": str(path), "message": f"Start menu shortcut {status}: {path}"}


def remove_shortcut() -> dict[str, str]:
    """Delete the Start-menu shortcut, and nothing else."""
    _require_windows()
    path = shortcut_path()
    if path.is_dir() and not path.is_symlink():
        raise RuntimeError(f"{path} is not a shortcut file; nothing was removed.")
    if not path.exists() and not path.is_symlink():
        return {"status": "absent", "path": str(path), "message": f"There is no Start menu shortcut at {path}."}
    path.unlink()
    return {"status": "removed", "path": str(path), "message": f"Start menu shortcut removed: {path}"}


def _ole32() -> Any:
    """``ole32`` as the folder dialog loads it (a function, so tests put a double in its place)."""
    return desktop_picker._ole32()


def _checked(result: int, what: str) -> None:
    if result != 0:
        raise RuntimeError(f"The shortcut could not be written ({what} failed with 0x{result & 0xFFFFFFFF:08X}).")


def _write_shell_link_sta(path: Path, *, target: str, arguments: str, working_dir: str, icon: tuple[str, int],
                          description: str) -> None:
    """Write the ``.lnk`` through the shell's ``IShellLinkW`` and ``IPersistFile`` (COM, by ctypes)."""
    ole32 = _ole32()
    init = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED) & 0xFFFFFFFF
    if init not in (_S_OK, _S_FALSE, _RPC_E_CHANGED_MODE):
        raise RuntimeError(f"The shortcut could not be written (COM failed with 0x{init:08X}).")
    link = ctypes.c_void_p()
    persist = ctypes.c_void_p()
    try:
        clsid = desktop_picker._guid_buffer(_CLSID_SHELL_LINK)
        iid = desktop_picker._guid_buffer(_IID_ISHELL_LINK_W)
        _checked(ole32.CoCreateInstance(ctypes.byref(clsid), None, _CLSCTX_INPROC_SERVER, ctypes.byref(iid),
                                        ctypes.byref(link)), "CoCreateInstance")
        if not link.value:
            raise RuntimeError("The shortcut could not be written (no shell link object).")
        vtbl = desktop_picker._vtbl(link)
        text = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)
        release = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
        try:
            for slot, value, what in ((_LINK_PATH, target, "SetPath"), (_LINK_ARGUMENTS, arguments, "SetArguments"),
                                      (_LINK_WORKING_DIR, working_dir, "SetWorkingDirectory"),
                                      (_LINK_DESCRIPTION, description, "SetDescription")):
                _checked(text(vtbl[slot])(link, value), what)
            set_icon = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_int)(vtbl[_LINK_ICON])
            _checked(set_icon(link, icon[0], icon[1]), "SetIconLocation")
            query = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.POINTER(ctypes.c_void_p))(vtbl[_LINK_QUERY])
            persist_iid = desktop_picker._guid_buffer(_IID_IPERSIST_FILE)
            _checked(query(link, ctypes.byref(persist_iid), ctypes.byref(persist)), "QueryInterface")
            if not persist.value:
                raise RuntimeError("The shortcut could not be written (no file interface).")
            persist_vtbl = desktop_picker._vtbl(persist)
            try:
                save = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR,
                                          wintypes.BOOL)(persist_vtbl[_PERSIST_SAVE])
                _checked(save(persist, str(path), True), "Save")
            finally:
                release(persist_vtbl[_PERSIST_RELEASE])(persist)
        finally:
            release(vtbl[_LINK_RELEASE])(link)
    finally:
        if init in (_S_OK, _S_FALSE):
            ole32.CoUninitialize()


def _write_shell_link(path: Path, *, target: str, arguments: str, working_dir: str, icon: tuple[str, int],
                      description: str) -> None:
    """Write the shortcut on a COM thread of its own, as the folder dialog runs."""
    desktop_picker._on_sta_thread(
        lambda: _write_shell_link_sta(Path(path), target=target, arguments=arguments, working_dir=working_dir,
                                      icon=icon, description=description),
        "win32-shortcut")
