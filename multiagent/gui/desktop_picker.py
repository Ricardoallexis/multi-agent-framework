# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Desktop native folder picker abstraction (CAR-T01), and its file twin (EXA-T17).

In browser mode on Windows, opens the native OS folder dialog via COM
``IFileOpenDialog`` with ``FOS_PICKFOLDERS`` using standard-library ``ctypes``
(zero external dependencies). Tests inject a fake ``folder_picker``. The app
window (``APP-T01``, :mod:`multiagent.gui.desktop`) registers its own dialogs
while it is open via :func:`set_folder_backend` and :func:`set_file_backend`,
behind the same routes and the same lock.

:func:`pick_file` is the same dialog without ``FOS_PICKFOLDERS`` (a file that must exist, with an optional filter of
file names). Both share one lock, so only one native dialog is open at a time.
"""
from __future__ import annotations

import contextlib
import ctypes
import inspect
import os
import threading
import uuid
from collections.abc import Callable, Sequence
from ctypes import wintypes
from pathlib import Path

from ..services.errors import INVALID_STATE, ServiceError

_COINIT_APARTMENTTHREADED = 0x2
_COINIT_DISABLE_OLE1DDE = 0x4
_CLSCTX_INPROC_SERVER = 0x1
_RPC_E_CHANGED_MODE = 0x80010106
_ERROR_CANCELLED = 0x800704C7
_S_OK = 0x0
_S_FALSE = 0x1
_UOI_FLAGS = 1
_WSF_VISIBLE = 0x1
_WS_POPUP = 0x80000000
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TOOLWINDOW = 0x00000080
_SM_CXSCREEN = 0
_SM_CYSCREEN = 1

FOS_NOCHANGEDIR = 0x00000008
FOS_PICKFOLDERS = 0x00000020
FOS_FORCEFILESYSTEM = 0x00000040
FOS_PATHMUSTEXIST = 0x00000800
FOS_FILEMUSTEXIST = 0x00001000
_SIGDN_FILESYSPATH = 0x80058000
_SLOT_SET_FILE_TYPES = 4

_CLSID_FILE_OPEN_DIALOG = "{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}"
_IID_IFILE_OPEN_DIALOG = "{D57C7288-D4AD-4768-BE02-9D969532D960}"

_DIALOG_LOCK = threading.Lock()
_CUSTOM_FOLDER_BACKEND: Callable[..., str | Path | None] | None = None
_CUSTOM_FILE_BACKEND: Callable[..., str | Path | None] | None = None
_WM_CLOSE = 0x0010
_REQUIRE_OWNER = False                    # GUI5-T47: the app window asks for «never open the dialog with no owner»
_ACTIVE_OWNERS: set[int] = set()          # the owner windows of the dialogs open right now
_ACTIVE_LOCK = threading.Lock()
_CLOSING = False                          # the app window is closing: no new owner is registered (under _ACTIVE_LOCK)
DEFAULT_FILE_TITLE = "Select a program"


class _FilterSpec(ctypes.Structure):
    """``COMDLG_FILTERSPEC``: the name shown in the dialog and its ``;``-separated file name patterns."""
    _fields_ = [("pszName", wintypes.LPCWSTR), ("pszSpec", wintypes.LPCWSTR)]


def folder_dialog_options(current: int) -> int:
    """The options of the folder dialog: folders only, real file-system paths that exist, the working folder untouched."""
    return current | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST | FOS_NOCHANGEDIR


def file_dialog_options(current: int) -> int:
    """The options of the file dialog: the folder dialog's, but a file that must exist instead of a folder."""
    return (current & ~FOS_PICKFOLDERS) | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST | FOS_FILEMUSTEXIST | FOS_NOCHANGEDIR


def _already_open(message: str = "A folder selection dialog is already open") -> ServiceError:
    return ServiceError(
        INVALID_STATE,
        message,
        status=409,
        details={"reason": "dialog_already_open"},
    )


def _unavailable(message: str = "No interactive desktop folder dialog is available") -> ServiceError:
    return ServiceError(
        INVALID_STATE,
        message,
        status=409,
        details={"reason": "desktop_dialog_unavailable"},
    )


def _is_interactive_desktop() -> bool:
    """True when running in an interactive Windows desktop session."""
    if os.name != "nt":
        return False
    try:
        class _UserObjectFlags(ctypes.Structure):
            _fields_ = [
                ("fInherit", wintypes.BOOL),
                ("fReserved", wintypes.BOOL),
                ("dwFlags", wintypes.DWORD),
            ]

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetProcessWindowStation.argtypes = []
        user32.GetProcessWindowStation.restype = wintypes.HANDLE
        user32.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetUserObjectInformationW.restype = wintypes.BOOL

        winsta = user32.GetProcessWindowStation()
        if not winsta:
            return False
        flags = _UserObjectFlags()
        needed = wintypes.DWORD()
        ok = user32.GetUserObjectInformationW(
            winsta, _UOI_FLAGS, ctypes.byref(flags), ctypes.sizeof(flags), ctypes.byref(needed)
        )
        return bool(ok and (flags.dwFlags & _WSF_VISIBLE))
    except Exception:  # noqa: BLE001 - fail closed if desktop session cannot be verified
        return False


def _guid_buffer(guid_text: str) -> ctypes.Array[ctypes.c_ubyte]:
    return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(guid_text).bytes_le)


def _vtbl(com_ptr: ctypes.c_void_p) -> ctypes.POINTER(ctypes.c_void_p):
    return ctypes.cast(
        ctypes.cast(com_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
        ctypes.POINTER(ctypes.c_void_p),
    )


def _ole32():
    """``ole32`` with the calls the dialog needs (a function, so tests put a double in its place)."""
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    return ole32


def _user32():
    """``user32`` with the calls the dialog's owner window needs (a function, so tests put a double in its place)."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    return user32


def _bring_to_front(user32, owner: int) -> None:
    """Ask Windows to make ``owner`` the foreground window; best effort, Windows may refuse it.

    The browser holds the foreground when the person clicks, and a background process may not take it; sharing the
    browser's input thread for this one call is the documented way to be allowed. It is given back at once."""
    try:
        foreground = user32.GetForegroundWindow()
        other = int(user32.GetWindowThreadProcessId(foreground, None) or 0) if foreground else 0
        current = threading.get_native_id()
        attached = bool(other and other != current and user32.AttachThreadInput(current, other, True))
        try:
            user32.SetForegroundWindow(owner)
            user32.BringWindowToTop(owner)
        finally:
            if attached:
                user32.AttachThreadInput(current, other, False)
    except Exception:  # noqa: BLE001 - the dialog still opens, only maybe behind the browser
        pass


@contextlib.contextmanager
def _foreground_owner():
    """A hidden, topmost window that owns the folder dialog, so the dialog opens in front of the browser (GUI5-T26).

    The server is not the foreground app when the person clicks in the browser, and a dialog with no owner could open
    behind it. A window owned by a topmost window stays above the others. The owner is never shown, sits mid-screen (the
    dialog centres on it) and is destroyed afterwards on the same thread. Yields its handle, or ``None`` when it could
    not be made: the dialog then opens with no owner, as before."""
    try:
        user32 = _user32()
        x = max(int(user32.GetSystemMetrics(_SM_CXSCREEN)) // 2, 0)
        y = max(int(user32.GetSystemMetrics(_SM_CYSCREEN)) // 2, 0)
        owner = user32.CreateWindowExW(_WS_EX_TOPMOST | _WS_EX_TOOLWINDOW, "STATIC", "", _WS_POPUP,
                                       x, y, 0, 0, None, None, None, None)
    except Exception:  # noqa: BLE001 - no owner window: the dialog opens as before
        owner = None
    if not owner:
        yield None
        return
    with _ACTIVE_LOCK:
        refused = _CLOSING                 # registering and the close snapshot share this lock: none slips between
        if not refused:
            _ACTIVE_OWNERS.add(int(owner))
    if refused:
        try:
            user32.DestroyWindow(owner)
        except Exception:  # noqa: BLE001
            pass
        raise _unavailable()               # the window is closing: the caller answers «cancelled»
    try:
        _bring_to_front(user32, owner)
        yield owner
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_OWNERS.discard(int(owner))
        try:
            user32.DestroyWindow(owner)
        except Exception:  # noqa: BLE001 - the window ends with the thread anyway
            pass


def _open_windows_folder_dialog_sta(title: str) -> str | None:
    """Create and run COM ``IFileOpenDialog`` with ``FOS_PICKFOLDERS`` on the current STA thread, owned by a hidden
    topmost window so it opens in front of the browser."""
    return _open_windows_dialog_sta(title, pick_folders=True)


def _open_windows_file_dialog_sta(title: str, filters: Sequence[tuple[str, str]] = ()) -> str | None:
    """The same COM dialog for one existing file (EXA-T17), with ``filters`` as its file types when there are any."""
    return _open_windows_dialog_sta(title, pick_folders=False, filters=filters)


def _open_windows_dialog_sta(title: str, *, pick_folders: bool,
                             filters: Sequence[tuple[str, str]] = ()) -> str | None:
    """Run COM ``IFileOpenDialog`` on the current STA thread for a folder or for a file; ``None`` when cancelled."""
    ole32 = _ole32()

    init_hr = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED | _COINIT_DISABLE_OLE1DDE) & 0xFFFFFFFF
    if init_hr in (_S_OK, _S_FALSE):
        should_uninit = True
    elif init_hr == _RPC_E_CHANGED_MODE:
        should_uninit = False
    else:
        raise _unavailable()

    dialog = ctypes.c_void_p()
    shell_item = ctypes.c_void_p()
    path_ptr = wintypes.LPWSTR()
    try:
        clsid = _guid_buffer(_CLSID_FILE_OPEN_DIALOG)
        iid = _guid_buffer(_IID_IFILE_OPEN_DIALOG)
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid), None, _CLSCTX_INPROC_SERVER, ctypes.byref(iid), ctypes.byref(dialog)
        )
        if hr != 0 or not dialog.value:
            raise _unavailable()

        vtbl = _vtbl(dialog)
        release_dialog = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtbl[2])
        show_dialog = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.HWND)(vtbl[3])
        set_file_types = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.UINT,
                                            ctypes.POINTER(_FilterSpec))(vtbl[_SLOT_SET_FILE_TYPES])
        set_options = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.DWORD)(vtbl[9])
        get_options = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD))(vtbl[10])
        set_title = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)(vtbl[17])
        get_result = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(vtbl[20])

        try:
            opts = wintypes.DWORD()
            if get_options(dialog, ctypes.byref(opts)) != 0:
                raise _unavailable()
            wanted_opts = folder_dialog_options(opts.value) if pick_folders else file_dialog_options(opts.value)
            if set_options(dialog, wanted_opts) != 0:
                raise _unavailable()
            if filters and not pick_folders:
                specs = (_FilterSpec * len(filters))(*(_FilterSpec(name, spec) for name, spec in filters))
                set_file_types(dialog, len(filters), specs)     # best effort: without it every file is listed
            if title:
                set_title(dialog, title)
            with _foreground_owner() as owner:
                if owner is None and (_REQUIRE_OWNER or _CLOSING):
                    raise _unavailable()      # never open with no owner: the caller falls back to another dialog
                show_hr = show_dialog(dialog, owner)
            if (show_hr & 0xFFFFFFFF) == _ERROR_CANCELLED:
                return None
            if show_hr != 0:
                raise _unavailable()
            if get_result(dialog, ctypes.byref(shell_item)) != 0 or not shell_item.value:
                raise _unavailable()

            item_vtbl = _vtbl(shell_item)
            release_item = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(item_vtbl[2])
            get_display_name = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR)
            )(item_vtbl[5])
            try:
                if get_display_name(shell_item, _SIGDN_FILESYSPATH, ctypes.byref(path_ptr)) != 0:
                    raise _unavailable()
                if not path_ptr.value:
                    return None
                return ctypes.wstring_at(path_ptr.value)
            finally:
                if path_ptr.value:
                    ole32.CoTaskMemFree(path_ptr)
                release_item(shell_item)
        finally:
            release_dialog(dialog)
    finally:
        if should_uninit:
            ole32.CoUninitialize()


def _on_sta_thread(work: Callable[[], str | None], name: str) -> str | None:
    """Run a COM dialog on a dedicated STA thread so FastAPI worker threads keep clean COM state."""
    outcome: dict[str, object] = {}

    def runner() -> None:
        try:
            outcome["path"] = work()
        except BaseException as exc:  # noqa: BLE001 - re-raised on calling thread
            outcome["error"] = exc

    thread = threading.Thread(target=runner, name=name, daemon=True)
    thread.start()
    thread.join()
    if "error" in outcome:
        raise outcome["error"]  # type: ignore[misc]
    result = outcome.get("path")
    return str(result) if result else None


def _open_windows_folder_dialog(title: str = "Select project folder") -> str | None:
    """Run the folder dialog on a dedicated STA thread so FastAPI worker threads keep clean COM state."""
    return _on_sta_thread(lambda: _open_windows_folder_dialog_sta(title), "win32-folder-picker")


def _open_windows_file_dialog(title: str = DEFAULT_FILE_TITLE, filters: Sequence[tuple[str, str]] = ()) -> str | None:
    """Run the file dialog on its own STA thread, as the folder dialog does."""
    return _on_sta_thread(lambda: _open_windows_file_dialog_sta(title, filters), "win32-file-picker")


def folder_picker(*, title: str = "Select project folder") -> str | None:
    """Open the native OS folder dialog and return the chosen folder path or ``None`` if cancelled."""
    if not _is_interactive_desktop():
        raise _unavailable()
    return _open_windows_folder_dialog(title=title)


def file_picker(*, title: str = DEFAULT_FILE_TITLE, filters: Sequence[tuple[str, str]] = ()) -> str | None:
    """Open the native OS file dialog and return the chosen file path, or ``None`` if cancelled (EXA-T17)."""
    if not _is_interactive_desktop():
        raise _unavailable("No interactive desktop file dialog is available")
    return _open_windows_file_dialog(title, filters)


def allow_dialogs() -> None:
    """A new app window opened: dialogs may register their owners again (the closing state ends only here)."""
    global _CLOSING
    with _ACTIVE_LOCK:
        _CLOSING = False


def set_require_owner(required: bool) -> None:
    """With ``required`` the COM dialog is never shown without its topmost owner (it reports «unavailable» instead)."""
    global _REQUIRE_OWNER
    _REQUIRE_OWNER = bool(required)


def close_active_dialogs() -> None:
    """Ask every open dialog's owner window to close, which ends the dialog it owns (the app window is closing).

    The owner is closed from its own thread (``WM_CLOSE`` is posted), so the dialog is never left with a topmost owner."""
    global _CLOSING
    with _ACTIVE_LOCK:
        _CLOSING = True                    # from here on no dialog may register an owner
        owners = list(_ACTIVE_OWNERS)
    if not owners:
        return
    try:
        user32 = _user32()
        for owner in owners:
            user32.PostMessageW(owner, _WM_CLOSE, 0, 0)
    except Exception:  # noqa: BLE001 - the dialog ends with the process anyway
        pass


def set_folder_backend(backend: Callable[..., str | Path | None] | None) -> None:
    """Register or clear the app window's folder backend (``APP-T01``: set while the window is open)."""
    global _CUSTOM_FOLDER_BACKEND
    _CUSTOM_FOLDER_BACKEND = backend


def set_file_backend(backend: Callable[..., str | Path | None] | None) -> None:
    """Register or clear the desktop window file backend (the twin of :func:`set_folder_backend`)."""
    global _CUSTOM_FILE_BACKEND
    _CUSTOM_FILE_BACKEND = backend


def _accepted(target: Callable[..., object]) -> set[str] | None:
    """The keyword names ``target`` takes, or ``None`` when it takes any (``**kwargs``) or cannot be inspected."""
    try:
        parameters = inspect.signature(target).parameters.values()
    except (TypeError, ValueError):
        return set()
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters):
        return None
    return {p.name for p in parameters}


def _invoke_picker(target: Callable[..., str | Path | None], *, title: str, **extra: object) -> str | Path | None:
    """Call ``target`` with ``title`` (and ``extra``) when it takes them: a double may take nothing."""
    accepted = _accepted(target)
    given = {"title": title, **extra}
    return target(**{key: value for key, value in given.items() if accepted is None or key in accepted})


def pick_folder(
    picker: Callable[..., str | Path | None] | None = None,
    *,
    title: str = "Select project folder",
) -> str | None:
    """Acquire the single-dialog lock and obtain one folder path from the native dialog or injected double."""
    if not _DIALOG_LOCK.acquire(blocking=False):
        raise _already_open()
    try:
        target = picker if picker is not None else (
            _CUSTOM_FOLDER_BACKEND if _CUSTOM_FOLDER_BACKEND is not None else folder_picker
        )
        selected = _invoke_picker(target, title=title)
        if selected is None:
            return None
        return str(os.fspath(selected))
    finally:
        _DIALOG_LOCK.release()


def pick_file(
    picker: Callable[..., str | Path | None] | None = None,
    *,
    title: str = DEFAULT_FILE_TITLE,
    filters: Sequence[tuple[str, str]] = (),
) -> str | None:
    """Obtain one file path from the native file dialog (or an injected double), under the lock of the folder dialog."""
    if not _DIALOG_LOCK.acquire(blocking=False):
        raise _already_open("A file or folder selection dialog is already open")
    try:
        target = picker if picker is not None else (
            _CUSTOM_FILE_BACKEND if _CUSTOM_FILE_BACKEND is not None else file_picker
        )
        wanted = tuple((str(name), str(spec)) for name, spec in filters)
        selected = _invoke_picker(target, title=title, filters=wanted)
        if selected is None:
            return None
        return str(os.fspath(selected))
    finally:
        _DIALOG_LOCK.release()
