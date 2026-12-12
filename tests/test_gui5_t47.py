# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T47: the folder dialog of the desktop window opens in front, and the folder list is not revalidated every time.

No real dialog opens here: Windows' COM dialog, its owner window and pywebview's window are test doubles."""
from __future__ import annotations

import shutil
import sys
import threading
from pathlib import Path

import pytest

from multiagent.gui import desktop, desktop_picker
from multiagent.services import ApplicationServices, ServiceError
from multiagent.services import project_folders as folders_module
from tests.test_gui_desktop import ORIGIN, FakeServer, FakeWebview, FakeWindow
from tests.test_gui_project_folders import FakeDialog, FakeOle32, FakeUser32
from tests.test_project_folders import _make_settings

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="the folder dialog is a Windows COM dialog")


# -------- the window's dialogs go through the dialog that opens in front --------

def _window(monkeypatch, *, interactive: bool = True):
    window = FakeWindow("title", ORIGIN + "/gui/", None, {})
    monkeypatch.setattr(desktop_picker, "_is_interactive_desktop", lambda: interactive)
    desktop.install_dialog_backends(window, FakeWebview)
    return window


@pytest.fixture(autouse=True)
def _clear_backends():
    yield
    desktop.remove_dialog_backends()          # backends, require-owner, window-open and the closing state
    desktop_picker.allow_dialogs()            # the closing state ends only when a window opens: reset it for the next test


@windows_only
def test_the_window_folder_dialog_goes_through_the_owner_in_front_and_never_pywebview(monkeypatch):
    events: list = []
    monkeypatch.setattr(desktop_picker, "_user32", lambda: FakeUser32(events))
    monkeypatch.setattr(desktop_picker, "_ole32", lambda: FakeOle32(events, FakeDialog(events)))
    window = _window(monkeypatch)
    assert desktop_picker.pick_folder(title="Choose a project folder") is None       # the double cancels
    kinds = [event[0] for event in events]
    assert kinds.count("create") == 1 and kinds.count("show") == 1
    assert kinds.index("create") < kinds.index("foreground") < kinds.index("show")
    assert ("show", 0x1234) in events                 # the dialog has the topmost owner, never none
    assert window.dialogs == []                       # pywebview's ownerless dialog was never asked


def test_the_window_dialogs_are_asked_once_each_and_in_front(monkeypatch):
    calls: list = []
    monkeypatch.setattr(desktop_picker, "_open_windows_folder_dialog",
                        lambda title="": calls.append(("folder", title)) or r"C:\Chosen")
    monkeypatch.setattr(desktop_picker, "_open_windows_file_dialog",
                        lambda title="", filters=(): calls.append(("file", title, tuple(filters))) or r"C:\a.cmd")
    window = _window(monkeypatch)
    assert desktop_picker.pick_folder(title="Folder please") == r"C:\Chosen"
    assert desktop_picker.pick_file(title="Program", filters=[("a", "a.cmd")]) == r"C:\a.cmd"
    assert calls == [("folder", "Folder please"), ("file", "Program", (("a", "a.cmd"),))]
    assert window.dialogs == []


def test_with_no_interactive_desktop_the_window_dialog_is_the_fallback_with_the_same_contract(monkeypatch):
    window = _window(monkeypatch, interactive=False)
    window.answer = (r"C:\FromWindow",)
    assert desktop_picker.pick_folder(title="x") == r"C:\FromWindow"
    window.answer = None
    assert desktop_picker.pick_folder() is None
    assert {d["type"] for d in window.dialogs} == {FakeWebview.FileDialog.FOLDER}


def test_a_dialog_already_open_is_not_answered_by_a_second_window_dialog(monkeypatch):
    def refused(title=""):
        raise desktop_picker._already_open()

    monkeypatch.setattr(desktop_picker, "_open_windows_folder_dialog", refused)
    window = _window(monkeypatch)
    with pytest.raises(ServiceError):
        desktop_picker.pick_folder()
    assert window.dialogs == []


# -------- the folder list reuses a recent validation --------

@pytest.fixture
def listing(tmp_path, monkeypatch):
    settings = _make_settings(tmp_path)
    services = ApplicationServices.create(settings, dry_run=True)
    folders = services.project_folders
    work = tmp_path / "workspace"
    work.mkdir()
    paths = []
    for index in range(5):
        path = work / f"project{index}"
        path.mkdir()
        if index % 2 == 0:
            (path / ".git").mkdir()
        folders.pick(picker=lambda path=path: str(path))
        paths.append(path)
    clock = [1000.0]
    monkeypatch.setattr(folders_module, "_clock", lambda: clock[0])
    seen: list[str] = []
    real = type(folders)._validate_path

    def counted(self, raw, **kwargs):
        seen.append(str(raw))
        return real(self, raw, **kwargs)

    monkeypatch.setattr(type(folders), "_validate_path", counted)
    yield type("Env", (), {"folders": folders, "paths": paths, "clock": clock, "seen": seen})
    services.runs.close()


def test_the_second_list_within_30_seconds_validates_nothing_again_and_says_the_same(listing):
    first = listing.folders.list()
    assert len(first) == 5 and len(listing.seen) == 5
    listing.clock[0] += 29
    second = listing.folders.list()
    assert len(listing.seen) == 5                      # at most one validation per folder in 30 s
    assert second == first                             # warnings and availability, identical
    listing.clock[0] += 2
    assert listing.folders.list() == first
    assert len(listing.seen) == 10                     # the cache expired: each folder validated once more


def test_a_deleted_folder_is_marked_once_its_cache_expires_and_at_once_on_launch(listing):
    listed = listing.folders.list()
    victim = next(item for item in listed if item["path"] == str(listing.paths[1].resolve()))
    shutil.rmtree(listing.paths[1])
    listing.clock[0] += 31
    after = {item["id"]: item for item in listing.folders.list()}
    assert after[victim["id"]]["available"] is False
    assert all(item["available"] for key, item in after.items() if key != victim["id"])
    # Launching validates live, with no cache: restore the folder and the launch sees it on the spot.
    listing.paths[1].mkdir()
    assert listing.folders.resolve_for_launch(victim["id"])["available"] is True
    shutil.rmtree(listing.paths[1])
    with pytest.raises(ServiceError):
        listing.folders.resolve_for_launch(victim["id"])


def test_choosing_a_folder_validates_live_even_when_the_list_is_cached(listing):
    listing.folders.list()
    listing.seen.clear()
    chosen = listing.folders.pick(picker=lambda: str(listing.paths[0]))
    assert chosen["folder"]["available"] is True
    assert listing.seen                                # pick() did not use the cache
    shutil.rmtree(listing.paths[3])
    with pytest.raises(ServiceError):
        listing.folders.pick(picker=lambda: str(listing.paths[3]))


def test_a_folder_that_changes_inside_is_noticed_without_waiting_for_the_cache(listing):
    before = {item["path"]: item for item in listing.folders.list()}
    plain = listing.paths[1]
    assert not (plain / ".git").exists()
    (plain / ".git").mkdir()                           # a repository appears: the folder's own mtime moves
    after = {item["path"]: item for item in listing.folders.list()}
    key = str(plain.resolve())
    assert after[key]["warnings"] != before[key]["warnings"] or len(listing.seen) > 5


# -------- review fixes: never without an owner, the fallback in front, closing the window, cache invalidation --------

class OwnerlessUser32:
    """``user32`` double: the owner window cannot be created, so a dialog would have no owner."""

    def GetSystemMetrics(self, index):
        return 100

    def CreateWindowExW(self, *args):
        return 0


class RecordingUser32(FakeUser32):
    def PostMessageW(self, hwnd, message, wparam, lparam):
        self.events.append(("post", hwnd, message))
        return True


@windows_only
def test_with_no_owner_window_the_com_dialog_never_opens_and_the_fallback_is_used_in_front(monkeypatch):
    events: list = []
    monkeypatch.setattr(desktop_picker, "_user32", lambda: OwnerlessUser32())
    monkeypatch.setattr(desktop_picker, "_ole32", lambda: FakeOle32(events, FakeDialog(events)))
    window = _window(monkeypatch)
    window.on_top = False
    tops: list = []

    window.answer = (r"C:\Fallback",)

    original = window.create_file_dialog

    def create(*args, **kwargs):
        tops.append(window.on_top)
        return original(*args, **kwargs)

    window.create_file_dialog = create
    assert desktop_picker.pick_folder(title="x") == r"C:\Fallback"
    assert [event for event in events if event[0] == "show"] == []      # the COM dialog was never shown
    assert tops == [True]                                               # the window was on top while its dialog was open
    assert window.on_top is False                                       # and it is given back


def test_the_require_owner_switch_follows_the_window(monkeypatch):
    _window(monkeypatch)
    assert desktop_picker._REQUIRE_OWNER is True
    desktop.remove_dialog_backends()
    assert desktop_picker._REQUIRE_OWNER is False and desktop._WINDOW_OPEN is False


@windows_only
def test_closing_the_window_closes_the_open_dialog_through_its_owner(monkeypatch):
    events: list = []
    monkeypatch.setattr(desktop_picker, "_user32", lambda: RecordingUser32(events))
    _window(monkeypatch)
    with desktop_picker._foreground_owner() as owner:                   # a dialog is open with this owner
        assert owner == 0x1234
        desktop.remove_dialog_backends()
        assert ("post", 0x1234, desktop_picker._WM_CLOSE) in events
    assert desktop_picker._ACTIVE_OWNERS == set()
    events.clear()
    desktop.remove_dialog_backends()                                    # nothing open: nothing posted
    assert events == []


def test_a_dialog_that_ends_because_the_window_closed_is_a_cancel_and_no_fallback(monkeypatch):
    def ended(title=""):
        desktop.remove_dialog_backends()          # the window closed while the dialog was open
        raise desktop_picker._unavailable()

    monkeypatch.setattr(desktop_picker, "_open_windows_folder_dialog", ended)
    window = _window(monkeypatch)
    assert desktop_picker.pick_folder() is None
    assert window.dialogs == []


def test_a_removed_or_readded_folder_never_reuses_an_old_check(listing):
    first = listing.folders.list()
    assert len(listing.folders._checks) == 5
    victim = first[0]
    listing.folders.remove(victim["id"])
    assert listing.folders._checks == {}               # the change dropped every cached check
    listing.folders.list()
    assert victim["path"] not in listing.folders._checks
    listing.seen.clear()
    listing.folders.pick(picker=lambda: victim["path"])          # added again, the folder's mtime unchanged
    listing.folders.list()
    assert victim["path"] in listing.seen                        # validated again, not served from the old check
    listing.clock[0] += 31
    listing.folders.list()
    assert len(listing.folders._checks) == 5                     # expired entries were replaced, none pile up


@windows_only
def test_a_picker_that_creates_its_owner_while_the_window_closes_is_cancelled_with_no_dialog(monkeypatch):
    events: list = []
    created, proceed = threading.Event(), threading.Event()

    class Racing(FakeUser32):
        def CreateWindowExW(self, *args):
            handle = super().CreateWindowExW(*args)
            created.set()                                  # the owner exists but is not registered yet
            assert proceed.wait(10)
            return handle

    monkeypatch.setattr(desktop_picker, "_user32", lambda: Racing(events))
    monkeypatch.setattr(desktop_picker, "_ole32", lambda: FakeOle32(events, FakeDialog(events)))
    window = _window(monkeypatch)
    outcome: dict = {}
    worker = threading.Thread(target=lambda: outcome.update(path=desktop_picker.pick_folder(title="x")), daemon=True)
    worker.start()
    assert created.wait(10)
    desktop.remove_dialog_backends()                       # the window closes between creating and registering
    proceed.set()
    worker.join(10)
    assert not worker.is_alive() and outcome == {"path": None}
    assert [event for event in events if event[0] == "show"] == []   # no dialog without a WM_CLOSE to end it
    assert ("destroy", 0x1234) in events and desktop_picker._ACTIVE_OWNERS == set()
    assert window.dialogs == []
    desktop.install_dialog_backends(window, FakeWebview)   # a new window ends the closing state
    assert desktop_picker._CLOSING is False


def test_a_list_that_began_before_a_change_does_not_store_its_checks(listing):
    folders = listing.folders
    started = folders._checks_generation
    entry = next(iter(folders._read_raw().values()))
    folders._write_raw(folders._read_raw())                # the registry changes while that list runs
    folders._present(entry, cached=True, generation=started)
    assert folders._checks == {}                           # its result was not stored
    folders._present(entry, cached=True)
    assert len(folders._checks) == 1


def test_lists_and_writes_at_the_same_time_do_not_break_the_cache(listing):
    folders, errors = listing.folders, []
    stop = threading.Event()

    def writer():
        while not stop.is_set():
            folders._invalidate_checks()               # what every write of the registry does to the cache
            stop.wait(0.001)                           # give the lists a turn

    thread = threading.Thread(target=writer, daemon=True)
    thread.start()
    try:
        for _ in range(20):
            try:
                assert len(folders.list()) == 5
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
    finally:
        stop.set()
        thread.join(10)
    assert errors == [] and not thread.is_alive()


@windows_only
def test_after_a_window_that_cannot_start_the_browser_picker_still_opens_with_its_owner(monkeypatch, tmp_path, capsys):
    events: list = []
    monkeypatch.setattr(desktop, "ServerThread", FakeServer)
    monkeypatch.setattr(desktop_picker, "_is_interactive_desktop", lambda: True)
    monkeypatch.setattr(desktop_picker, "_user32", lambda: FakeUser32(events))
    monkeypatch.setattr(desktop_picker, "_ole32", lambda: FakeOle32(events, FakeDialog(events)))
    opened: list = []
    outcome = desktop.run_window(object(), host="127.0.0.1", port=8123, base_url=ORIGIN + "/gui/", token="t", approval="a",
                                 webview=FakeWebview(start_error=RuntimeError("no .NET here")),
                                 storage_dir=tmp_path, browser_url="http://127.0.0.1:8123/gui/", open_browser=opened.append)
    assert outcome == "browser_fallback" and opened == ["http://127.0.0.1:8123/gui/"]
    assert desktop_picker._CLOSING is False and desktop_picker._REQUIRE_OWNER is False
    assert desktop_picker.pick_folder(title="Choose") is None          # the double cancels: it was not refused
    assert ("show", 0x1234) in events                                   # COM, with its topmost owner
