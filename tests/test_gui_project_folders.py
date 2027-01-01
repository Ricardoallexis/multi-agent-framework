# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T26: the «Folder» row of «New session», runs linked to a project folder and the folder dialog in front.

No real dialog opens here: the dialog, its owner window and the person's approval are test doubles."""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.gui import STATIC_DIR, desktop_picker
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from session_fixtures import make_stores, settings_for
from tests.test_gui9_launch import DOM_PRELUDE

ROOT = Path(__file__).resolve().parents[1]
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="the folder dialog is a Windows COM dialog")


# -------- the folder dialog opens in front of the browser --------

class FakeUser32:
    """The window calls the dialog's owner needs, recorded in order; no real window is made."""

    def __init__(self, events: list, *, hwnd: int = 0x1234, foreground: int = 0x99, thread: int = 4242):
        self.events, self.hwnd, self.foreground, self.thread = events, hwnd, foreground, thread

    def GetSystemMetrics(self, index):
        return (1920, 1080)[index]

    def CreateWindowExW(self, ex_style, class_name, title, style, x, y, width, height, parent, menu, instance, param):
        self.events.append(("create", ex_style, class_name, style, x, y, width, height, parent))
        return self.hwnd

    def GetForegroundWindow(self):
        return self.foreground

    def GetWindowThreadProcessId(self, hwnd, pid):
        return self.thread

    def AttachThreadInput(self, attach, attach_to, flag):
        self.events.append(("attach", attach_to, bool(flag)))
        return True

    def SetForegroundWindow(self, hwnd):
        self.events.append(("foreground", hwnd))
        return True

    def BringWindowToTop(self, hwnd):
        self.events.append(("top", hwnd))
        return True

    def DestroyWindow(self, hwnd):
        self.events.append(("destroy", hwnd))
        return True


class FakeDialog:
    """A COM ``IFileOpenDialog`` double: a real vtable of ctypes callbacks, so the code under test calls it as it calls
    Windows. ``Show`` records the owner window it receives and answers «cancelled»."""

    def __init__(self, events: list):
        self.events = events
        proto = ctypes.WINFUNCTYPE
        self._callbacks = {
            2: proto(wintypes.ULONG, ctypes.c_void_p)(lambda this: 0),
            3: proto(ctypes.c_long, ctypes.c_void_p, wintypes.HWND)(self._show),
            9: proto(ctypes.c_long, ctypes.c_void_p, wintypes.DWORD)(lambda this, options: 0),
            10: proto(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD))(self._get_options),
            17: proto(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)(lambda this, title: 0),
        }
        unused = proto(ctypes.c_long, ctypes.c_void_p)(lambda this: -1)        # E_FAIL for any other slot
        self._callbacks["unused"] = unused
        self._vtable = (ctypes.c_void_p * 27)()
        for index in range(27):
            self._vtable[index] = ctypes.cast(self._callbacks.get(index, unused), ctypes.c_void_p).value
        self._object = ctypes.c_void_p(ctypes.addressof(self._vtable))   # the object's first field is its vtable

    def _show(self, this, owner):
        self.events.append(("show", owner))
        return desktop_picker._ERROR_CANCELLED - (1 << 32)                # HRESULT_FROM_WIN32(ERROR_CANCELLED), signed

    @staticmethod
    def _get_options(this, options):
        options[0] = 0
        return 0

    @property
    def address(self) -> int:
        return ctypes.addressof(self._object)


class FakeOle32:
    def __init__(self, events: list, dialog: FakeDialog):
        self.events, self.dialog = events, dialog

    def CoInitializeEx(self, reserved, flags):
        return 0

    def CoCreateInstance(self, clsid, outer, context, iid, out):
        out._obj.value = self.dialog.address
        return 0

    def CoTaskMemFree(self, pointer):
        return None

    def CoUninitialize(self):
        self.events.append(("uninit",))


@windows_only
def test_the_folder_dialog_gets_a_hidden_topmost_owner_brought_to_the_front(monkeypatch):
    events: list = []
    monkeypatch.setattr(desktop_picker, "_user32", lambda: FakeUser32(events))
    monkeypatch.setattr(desktop_picker, "_ole32", lambda: FakeOle32(events, FakeDialog(events)))
    assert desktop_picker._open_windows_folder_dialog_sta("Choose a project folder") is None   # the person cancelled
    kinds = [event[0] for event in events]
    assert kinds.index("create") < kinds.index("foreground") < kinds.index("show") < kinds.index("destroy")
    create = events[kinds.index("create")]
    ex_style, class_name, style = create[1], create[2], create[3]
    assert ex_style & desktop_picker._WS_EX_TOPMOST and ex_style & desktop_picker._WS_EX_TOOLWINDOW
    assert style & 0x10000000 == 0                                          # WS_VISIBLE: the owner is never shown
    assert class_name == "STATIC" and create[4:6] == (960, 540)             # centred, so the dialog opens mid-screen
    assert ("show", 0x1234) in events and ("destroy", 0x1234) in events
    # Asking for the foreground borrows the browser's input thread for a moment and gives it back.
    assert ("attach", 4242, True) in events and ("attach", 4242, False) in events
    assert kinds[-1] == "uninit"


@windows_only
def test_without_an_owner_window_the_dialog_still_opens_as_before(monkeypatch):
    events: list = []
    monkeypatch.setattr(desktop_picker, "_user32", lambda: FakeUser32(events, hwnd=0))
    monkeypatch.setattr(desktop_picker, "_ole32", lambda: FakeOle32(events, FakeDialog(events)))
    assert desktop_picker._open_windows_folder_dialog_sta("Choose a project folder") is None
    assert ("show", None) in events
    assert not [event for event in events if event[0] in ("foreground", "destroy")]


def test_a_failing_window_library_never_stops_the_dialog(monkeypatch):
    def broken():
        raise OSError("no window library here")

    monkeypatch.setattr(desktop_picker, "_user32", broken)
    with desktop_picker._foreground_owner() as owner:
        assert owner is None


# -------- runs linked to a project folder --------

@pytest.fixture
def env(tmp_path):
    settings = settings_for(make_stores(tmp_path))          # every session store in tmp_path: nothing real is read
    services = ApplicationServices.create(settings)
    token = ensure_token(settings.gui_token_file)
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        yield SimpleNamespace(client=client, services=services, auth={"Authorization": f"Bearer {token}"})
    services.runs.close()


def run_body(**values) -> dict:
    return {"workflow_id": "social_post", "project_name": "Folder run", "execution_mode": "auto",
            "inputs": {"topic": "Synthetic", "platform": "Test", "audience": "Test", "instructions": "No calls"},
            **values}


def test_a_run_created_for_a_project_folder_is_listed_with_that_folder_once(env, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    folder_id = env.services.project_folders.pick(picker=lambda: str(project))["folder"]["id"]
    body = run_body(folder_id=folder_id, idempotency_key="folder-run-1")
    created = env.client.post("/gui/api/runs", headers=env.auth, json=body)
    assert created.status_code == 202, created.text
    run_id = created.json()["id"]
    again = env.client.post("/gui/api/runs", headers=env.auth, json=body)        # a retry is the same run
    assert again.json()["id"] == run_id
    linked = [event for event in env.services.runs.get(run_id)["events"] if event["event_type"] == "project_folder_linked"]
    assert [event["payload"] for event in linked] == [{"folder_id": folder_id}]
    listed = env.client.get("/gui/api/sessions", params={"folder_id": folder_id}, headers=env.auth)
    assert listed.status_code == 200, listed.text
    assert f"framework:{run_id}" in [session["id"] for session in listed.json()["sessions"]]
    # A run without a folder is not linked to it.
    plain = env.client.post("/gui/api/runs", headers=env.auth, json=run_body()).json()["id"]
    listed = env.client.get("/gui/api/sessions", params={"folder_id": folder_id}, headers=env.auth).json()
    assert f"framework:{plain}" not in [session["id"] for session in listed["sessions"]]


def test_a_run_for_an_unknown_folder_is_refused_before_it_is_made(env):
    before = env.services.runs.list(limit=200)
    refused = env.client.post("/gui/api/runs", headers=env.auth, json=run_body(folder_id="fld-000000000000"))
    assert refused.status_code == 404, refused.text
    assert env.services.runs.list(limit=200) == before
    for folder_id in ("", "x" * 65):
        assert env.client.post("/gui/api/runs", headers=env.auth, json=run_body(folder_id=folder_id)).status_code == 422
    # The preview renders prompts only: it takes no folder.
    preview = env.client.post("/gui/api/runs/preview", headers=env.auth,
                              json={"workflow_id": "social_post", "folder_id": "fld-000000000000"})
    assert preview.status_code == 422


# -------- the «Folder» row of «New session» (Node: a fake DOM and a fake server) --------

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
ALL_WARNINGS = ["wide_folder", "cloud_synced", "no_git_history", "framework_folder", "contains_framework"]
# What the person reads for each warning; the codes themselves never reach the screen.
WARNINGS = {
    "en": {
        "wide_folder": "This is a wide folder, such as Desktop or Documents: agents can see every file inside it. "
                       "Choose the project folder inside it if you can.",
        "cloud_synced": "This folder syncs with a cloud service. Agents may change many files at once and the sync can "
                        "clash; a local copy is safer.",
        "no_git_history": "This folder has no version history (git), so changes cannot be undone from a history. "
                          "Codex still works here.",
        "framework_folder": "This folder is part of the framework or its data. Reading is fine; letting agents edit it "
                            "can break the framework.",
        "contains_framework": "This folder contains the framework or its data. Reading is fine; letting agents edit it "
                              "can change the framework too.",
    },
    "es": {
        "wide_folder": "Es una carpeta amplia, como Escritorio o Documentos: los agentes pueden ver todos sus archivos. "
                       "Si puedes, elige la carpeta del proyecto que está dentro.",
        "cloud_synced": "Esta carpeta se sincroniza con un servicio en la nube. Los agentes pueden cambiar muchos archivos "
                        "a la vez y la sincronización puede chocar; una copia local es más segura.",
        "no_git_history": "Esta carpeta no tiene historial de versiones (git), así que los cambios no se pueden deshacer "
                          "desde un historial. Codex funciona igual aquí.",
        "framework_folder": "Esta carpeta es parte del framework o de sus datos. Leerla no tiene riesgo; dejar que los "
                            "agentes la editen puede romper el framework.",
        "contains_framework": "Esta carpeta contiene el framework o sus datos. Leerla no tiene riesgo; dejar que los "
                              "agentes la editen también puede cambiar el framework.",
    },
}
SITE = r"D:\Projects\Clients\Example\site-web"

FOLDER_SCENE = DOM_PRELUDE + r"""
  const { setCurrentMode } = await import(__GUI_MODE__);
  const { setLanguage } = await import(__I18N__);
  const { render, html } = await import(__PREACT__);
  const { NewSession } = await import(__NEW_SESSION__);
  const reply = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
  const refuse = (status, reason, extra = {}) => reply({ detail: { code: status === 404 ? "not_found" : "invalid_state",
    message: "Server message", details: { reason, ...extra } } }, status);
  const folder = (id, name, extra = {}) => ({ id, name, path: "D:\\Projects\\Clients\\Example\\" + name, permission: "read",
    office_id: null, area_id: null, project_name: null, mode: null, created_at: "2026-12-07T10:00:00Z",
    last_opened_at: "2026-12-07T10:00:00Z", available: true, unavailable_reason: null, warnings: [], ...extra });
  const warn = (...codes) => codes.map((code) => ({ code, message: "Server text for " + code }));
  const calls = [];
  const api = { folders: [], connections: [], executors: [], pick: null, routes: {}, sessions: {}, running: [] };
  const folderId = (path) => decodeURIComponent(path.split("/")[4]);
  globalThis.fetch = async (path, options = {}) => {
    const method = options.method || "GET";
    const body = options.body ? JSON.parse(options.body) : undefined;
    calls.push({ method, path, body });
    const own = api.routes[method + " " + path];
    if (own) return own(body);
    if (path === "/gui/api/offices") return reply({ offices: [] });
    if (path === "/gui/api/bundles") return reply([]);
    if (path.startsWith("/gui/api/workflows")) return reply([]);
    if (path === "/gui/api/connections") return reply({ connections: api.connections });
    if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
    if (path === "/gui/api/composer/executors") return reply({ executors: api.executors });
    if (path === "/gui/api/runs/preview") return reply({ routing: { steps: [] } });
    if (path === "/gui/api/project-folders" && method === "GET") return reply({ folders: api.folders });
    if (path === "/gui/api/project-folders/pick" && method === "POST") {
      return api.pick ? api.pick() : reply({ cancelled: true, folder: null });
    }
    if (path.startsWith("/gui/api/project-folders/")) {
      const found = api.folders.find((item) => item.id === folderId(path));
      if (!found) return refuse(404, "not_found");
      if (method === "PATCH" && path.endsWith("/permission")) {
        found.permission = body.permission;
        return reply({ folder: { ...found }, ...(body.permission === "read" ? { running_jobs: api.running } : {}) });
      }
      if (method === "PATCH") return reply({ folder: { ...found } });
      if (method === "POST" && path.endsWith("/permission/request")) {
        return reply({ approval_id: "apr-1", folder_id: found.id, permission: "write", sha256: "same", warnings: found.warnings,
          note: "Server note" });
      }
      if (method === "POST" && path.endsWith("/remove")) {
        api.folders = api.folders.filter((item) => item !== found);
        return reply({ removed: true, id: found.id });
      }
    }
    if (path.startsWith("/gui/api/sessions?") && method === "GET") {   // GUI5-T27: the sessions linked to a folder
      const folderId = new URLSearchParams(path.slice(path.indexOf("?") + 1)).get("folder_id");
      return reply({ sessions: api.sessions[folderId] || [], next_cursor: null, warnings: [], hint: null });
    }
    if (/^\/gui\/api\/approvals\/[^/]+\/challenge$/.test(path)) return reply({ code: "one-use-code", expires_in: 60, sha256: "same" });
    if (/^\/gui\/api\/approvals\/[^/]+\/decision$/.test(path)) return reply({ id: "apr-1", state: "approved" });
    if (path.startsWith("/gui/api/runs")) return reply([]);
    // ORQ-T73a/T73b: the two settings of agy's quota warning that the confirmation of a review chain reads, as by default.
    if (path === "/gui/api/settings/chain-quota-warning" && method === "GET") return reply({ mode: "ask", source: "default" });
    if (path === "/gui/api/settings/chain-quota-accept-scope" && method === "GET") return reply({ mode: "one_step", source: "default" });
    throw new Error("Unexpected fake API request: " + method + " " + path);
  };
  const byClass = (root, name) => allElements(root).find((node) => hasClass(node, name));
  const allByClass = (root, name) => allElements(root).filter((node) => hasClass(node, name));
  const byId = (root, id) => allElements(root).find((node) => node.id === id);
  const buttonNamed = (root, text) => allElements(root).find((node) => node.localName === "button" && node.textContent.trim() === text);
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const label = (root) => byClass(root, "ns-folder-btn-label")?.textContent;
  const pill = (root) => byClass(root, "ns-perm-pill")?.textContent.trim();
  const paragraphs = (node) => (node ? allElements(node).filter((item) => item.localName === "p").map((item) => item.textContent) : []);
  const folderCalls = (from = 0) => calls.slice(from).filter((call) => /^\/gui\/api\/(project-folders|approvals)/.test(call.path))
    .map((call) => [call.method, call.path, call.body ?? null]);
  const pause = (ms = 30) => new Promise((resolve) => setTimeout(resolve, ms));
  const openMenu = async (root, rows = null) => {
    if (!byClass(root, "ns-folder-menu")) click(byClass(root, "ns-folder-btn"));
    await waitUntil(() => Boolean(byClass(root, "ns-folder-choose")), 5000, "folder menu");
    if (rows !== null) await waitUntil(() => allByClass(root, "ns-folder-pick").length === rows, 5000, rows + " folder rows");
    return byClass(root, "ns-folder-menu");
  };
  const chooseRow = async (root, rows, name) => {
    await openMenu(root, rows);
    click(allByClass(root, "ns-folder-pick").find((node) => node.textContent.includes(name)));
    await waitUntil(() => label(root)?.endsWith(": " + name), 5000, "folder " + name);
  };
  const type = (root, text) => {
    const box = byId(root, "ns-composer-input");
    box.value = text;
    box.emit("input", { target: box, currentTarget: box });
  };
  // UX-T07: in simple mode the box opens on an app (or, with none active, on the screen with a model), so the screen is
  // settled once it shows the chosen app or the line that says to activate one.
  const settle = async (root) => {
    try {
      await waitUntil(() => Boolean(byClass(root, "ns-no-app") || / · /.test(byId(root, "ns-executor-trigger")?.textContent || "")),
        1500, "settled");
    } catch (_) { /* an app that offers no model is not chosen either */ }
  };
  const mount = async (lang, mode = "simple") => {
    setLanguage(lang);
    setCurrentMode(mode);
    location._hash = "#new";
    const root = document.createElement("div");
    render(html`<${NewSession} token="fake" mock=${true} />`, root);
    await waitUntil(() => Boolean(byClass(root, "ns-folder-bar")), 5000, "folder bar");
    if (mode === "simple") await settle(root);
    return root;
  };
  const chooseMode = async (root, value) => {
    const select = byId(root, "ns-mode-select");
    if (select) {
      select.value = value;
      select.emit("change", { target: select, currentTarget: select });
      return;
    }
    // UX-T07: simple mode has no mode select; the single session with a model is «Use a model instead of an app».
    if (value === "single" && !byId(root, "ns-single-model")) {
      click(byClass(root, "ns-plus"));
      await waitUntil(() => Boolean(buttonNamed(root, "Use a model instead of an app")), 5000, "model entry");
      click(buttonNamed(root, "Use a model instead of an app"));
    }
  };
"""


def run_folder_scene(scene: str) -> dict:
    script = (FOLDER_SCENE + scene) \
        .replace("__GUI_MODE__", json.dumps((JS / "gui-mode.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri())) \
        .replace("__PREACT__", json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())) \
        .replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri()))
    # by stdin: Windows takes no command line over 32 767 characters
    result = subprocess.run([NODE, "--input-type=module"], input=script, capture_output=True, text=True,
                            encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_the_folder_row_sits_above_the_context_row_and_lists_folders_only_when_opened():
    out = run_folder_scene(r"""
      const root = await mount("en");
      const shell = byClass(root, "ns-composer-shell");
      const order = shell.childNodes.filter((node) => node.nodeType === 1).map((node) => node.getAttribute("class"));
      // GUI5-T27: the start screen reads the list once for «Recent folders»; the row's menu reads it again when it opens.
      await waitUntil(() => calls.some((call) => call.path === "/gui/api/project-folders"), 5000, "recent folders read");
      await pause(60);
      const listedBeforeOpen = calls.filter((call) => call.path.startsWith("/gui/api/project-folders")).length;
      const button = byClass(root, "ns-folder-btn");
      let focused = 0;
      button.focus = () => { focused += 1; };
      const empty = { label: label(root), pill: Boolean(byClass(root, "ns-perm-pill")), where: byClass(root, "ns-where").textContent };
      api.folders = [folder("fld-1", "site-web"),
        folder("fld-2", "old-drive", { path: "E:\\old-drive", available: false, unavailable_reason: "drive_or_folder_missing" })];
      const menu = await openMenu(root, 2);
      const rows = allByClass(menu, "ns-folder-pick").map((node) => ({ text: node.textContent, title: node.getAttribute("title") }));
      const fields = allElements(menu).filter((node) => ["input", "textarea", "select"].includes(node.localName)).length;
      const buttons = allElements(menu).filter((node) => node.localName === "button").map((node) => node.textContent.trim());
      const expanded = button.getAttribute("aria-expanded");
      // Esc inside the list closes it and gives the focus back to the folder button.
      const escape = allByClass(menu, "ns-folder-pick")[0].emit("keydown", { key: "Escape", bubbles: true });
      await waitUntil(() => !byClass(root, "ns-folder-menu"), 5000, "menu closed by Esc");
      const afterEscape = { expanded: button.getAttribute("aria-expanded"), focused, prevented: escape.defaultPrevented };
      await chooseRow(root, 2, "site-web");
      const chosen = {
        title: byClass(root, "ns-folder-btn").getAttribute("title"),
        hidden: allElements(byClass(root, "ns-folder-btn")).filter((node) => hasClass(node, "sr-only")).map((node) => node.textContent),
        pill: pill(root), where: byClass(root, "ns-where").textContent, open: Boolean(byClass(root, "ns-folder-menu")),
      };
      // «+ Choose folder…» opens this PC's own folder window (the server's dialog); nothing is typed.
      api.pick = () => {
        const made = folder("fld-3", "Desktop", { path: "D:\\Shared\\Desktop", warnings: warn("wide_folder", "cloud_synced") });
        api.folders.push(made);
        return reply({ cancelled: false, folder: made });
      };
      await openMenu(root);
      click(byClass(root, "ns-folder-choose"));
      await waitUntil(() => label(root) === "Folder: Desktop", 5000, "folder from the dialog");
      const warnings = paragraphs(byClass(root, "ns-folder-warn"));
      const codes = /wide_folder|cloud_synced|Server text/.test(byClass(root, "ns-folder").textContent);
      // «Remove» takes a folder off the list only; the chosen folder stays.
      await openMenu(root, 3);
      click(allByClass(root, "ns-folder-remove").find((node) => (node.getAttribute("aria-label") || "").includes("old-drive")));
      await waitUntil(() => allByClass(root, "ns-folder-pick").length === 2, 5000, "row removed");
      const afterRemove = { label: label(root), rows: allByClass(root, "ns-folder-pick").map((node) => node.getAttribute("title")) };
      click(byClass(root, "ns-folder-clear"));
      await waitUntil(() => label(root) === "Folder: choose a project folder…", 5000, "no folder again");
      const cleared = { pill: Boolean(byClass(root, "ns-perm-pill")), where: byClass(root, "ns-where").textContent,
        warn: Boolean(byClass(root, "ns-folder-warn")) };
      console.log(JSON.stringify({ order, listedBeforeOpen, empty, rows, fields, buttons, expanded, afterEscape, chosen,
        warnings, codes, afterRemove, cleared, calls: folderCalls() }));
      render(null, root);
    """)
    assert out["order"][:2] == ["ns-folder", "ns-composer-context"]
    assert out["listedBeforeOpen"] == 1
    assert out["empty"]["label"] == "Folder: choose a project folder…" and out["empty"]["pill"] is False
    assert "Folder:" not in out["empty"]["where"]
    first, second = out["rows"]
    assert first["title"] == SITE and "site-web" in first["text"] and SITE in first["text"]
    assert second["title"] == r"E:\old-drive" and "Unavailable" in second["text"]
    assert out["fields"] == 0
    assert "+ Choose folder…" in out["buttons"] and out["buttons"].count("Remove") == 2
    assert not [text for text in out["buttons"] if re.search(r"new folder|create|subfolder", text, re.I)]
    assert out["expanded"] == "true"
    assert out["afterEscape"] == {"expanded": "false", "focused": 1, "prevented": True}
    assert out["chosen"] == {"title": SITE, "hidden": [SITE], "pill": "Read only",
                             "where": out["chosen"]["where"], "open": False}
    assert "Folder: site-web (groups this conversation; agents do not work in it)" in out["chosen"]["where"]
    assert out["warnings"] == [WARNINGS["en"]["wide_folder"], WARNINGS["en"]["cloud_synced"]]
    assert out["codes"] is False
    assert out["afterRemove"] == {"label": "Folder: Desktop", "rows": [SITE, r"D:\Shared\Desktop"]}
    assert out["cleared"]["pill"] is False and out["cleared"]["warn"] is False
    assert "Folder:" not in out["cleared"]["where"]
    assert out["calls"] == [
        ["GET", "/gui/api/project-folders", None],
        ["GET", "/gui/api/project-folders", None],
        ["GET", "/gui/api/project-folders", None],
        ["PATCH", "/gui/api/project-folders/fld-1", {"touch": True}],
        ["GET", "/gui/api/project-folders", None],
        ["POST", "/gui/api/project-folders/pick", {"language": "en"}],
        ["GET", "/gui/api/project-folders", None],
        ["POST", "/gui/api/project-folders/fld-2/remove", {}],
    ]


@needs_node
def test_the_five_folder_warnings_read_in_plain_words_in_english_and_spanish():
    out = run_folder_scene(r"""
      const results = {};
      for (const lang of ["en", "es"]) {
        const root = await mount(lang);
        api.pick = () => reply({ cancelled: false, folder: folder("fld-7", "workspace", {
          warnings: warn("wide_folder", "cloud_synced", "no_git_history", "framework_folder", "contains_framework") }) });
        await openMenu(root);
        click(byClass(root, "ns-folder-choose"));
        await waitUntil(() => Boolean(byClass(root, "ns-perm-pill")), 5000, "picked in " + lang);
        results[lang] = { label: label(root), pill: pill(root), warnings: paragraphs(byClass(root, "ns-folder-warn")),
          codes: /wide_folder|cloud_synced|no_git_history|framework_folder|contains_framework|Server text/
            .test(byClass(root, "ns-folder").textContent),
          where: byClass(root, "ns-where").textContent };
        render(null, root);
      }
      console.log(JSON.stringify(results));
    """)
    for lang, label, permission, note in (("en", "Folder", "Read only", "groups this conversation; agents do not work in it"),
                                          ("es", "Carpeta", "Solo lectura", "agrupa esta conversación; los agentes no trabajan en ella")):
        case = out[lang]
        assert case["warnings"] == [WARNINGS[lang][code] for code in ALL_WARNINGS], lang
        assert case["label"] == f"{label}: workspace" and case["pill"] == permission and case["codes"] is False, lang
        assert f"{label}: workspace ({note})" in case["where"], lang


def test_the_write_note_and_the_help_say_that_a_running_job_can_keep_editing_in_both_languages():
    for language, help_file in (("en", STATIC_DIR / "js" / "help-text-shell.js"), ("es", STATIC_DIR / "i18n" / "es" / "shell.js")):
        running, stop = ("already running", "stop it") if language == "en" else ("ya en marcha", "detengas")
        source = (STATIC_DIR / "i18n" / language / "new-session.js").read_text(encoding="utf-8")
        note = next(line for line in source.splitlines() if '"new_session.folder_write_note"' in line)
        assert running in note and stop in note
        told = [line for line in help_file.read_text(encoding="utf-8").splitlines()
                if ("«Can edit» needs" if language == "en" else "«Puede editar» necesita") in line]
        assert len(told) == 2 and all(running in line and stop in line for line in told)     # advanced and simple


@needs_node
@pytest.mark.parametrize("language,read_only", [("en", "Read only"), ("es", "Solo lectura")])
def test_going_back_to_read_only_says_how_many_running_jobs_may_keep_editing(language, read_only):
    job = [{"task_id": "gui-executor-" + str(n) * 32, "title": f"Job {n}"} for n in range(1, 6)]
    cases = {"none": [], "one": job[:1], "two": [job[0], {"task_id": "T7", "title": "From a plan"}], "five": job, "unknown": None}
    out = run_folder_scene("""
      const CASES = __CASES__, LANGUAGE = __LANGUAGE__, READ_ONLY = __READ_ONLY__, WORDS = __WORDS__;
      const root = await mount(LANGUAGE);
      api.folders = [folder("fld-1", "site-web", { permission: "write" }), folder("fld-2", "blog")];
      const notice = () => byClass(root, "ns-folder-running");
      const said = {};
      for (const [name, jobs] of Object.entries(CASES)) {
        api.running = jobs;
        api.folders[0].permission = "write";
        await chooseRow(root, 2, "blog");
        const elsewhere = Boolean(notice());
        await chooseRow(root, 2, "site-web");
        click(byClass(root, "ns-perm-pill"));
        await waitUntil(() => pill(root) === READ_ONLY, 5000, "read only");
        await pause();
        const box = notice();
        said[name] = { elsewhere, text: box ? paragraphs(box)[0] : null, role: box?.getAttribute("role") || null,
          links: box ? allElements(box).filter((node) => node.localName === "a").map((node) => [node.textContent, node.getAttribute("href")]) : [] };
      }
      // Reading one of those chats takes the bar away; the notice is there again on the way back.
      api.running = CASES.two;
      api.folders[0].permission = "write";
      await chooseRow(root, 2, "blog");
      await chooseRow(root, 2, "site-web");
      click(byClass(root, "ns-perm-pill"));
      await waitUntil(() => pill(root) === READ_ONLY && Boolean(notice()), 5000, "read only again");
      location.hash = allElements(notice()).find((node) => node.localName === "a").getAttribute("href");
      await waitUntil(() => !byClass(root, "ns-folder-bar"), 5000, "the chat is open");
      location.hash = "#new";
      await waitUntil(() => Boolean(byClass(root, "ns-folder-bar")), 5000, "back from the chat");
      await settle(root);          // with no app the screen changes once its lists arrive, and the row is made again
      said.back = notice() ? paragraphs(notice())[0] : null;
      // The note to let agents edit again takes the place of the notice; saying no brings it back, and saying yes ends it.
      api.running = CASES.one;
      click(byClass(root, "ns-perm-pill"));
      await waitUntil(() => Boolean(byClass(root, "ns-folder-confirm")), 5000, "asked again");
      said.asked = Boolean(notice());
      click(buttonNamed(root, WORDS[1]));
      await waitUntil(() => !byClass(root, "ns-folder-confirm"), 5000, "the answer was no");
      said.refused = notice() ? paragraphs(notice())[0] : null;
      click(byClass(root, "ns-perm-pill"));
      await waitUntil(() => Boolean(byClass(root, "ns-folder-confirm")), 5000, "asked once more");
      click(buttonNamed(root, WORDS[0]));
      await waitUntil(() => pill(root) === WORDS[2], 5000, "can edit");
      said.granted = Boolean(notice());
      console.log(JSON.stringify(said));
      render(null, root);
    """.replace("__CASES__", json.dumps(cases)).replace("__LANGUAGE__", json.dumps(language))
        .replace("__READ_ONLY__", json.dumps(read_only)).replace("__WORDS__", json.dumps(
            ["Let agents edit site-web", "Keep read only", "Can edit"] if language == "en"
            else ["Dejar que los agentes editen site-web", "Mantener solo lectura", "Puede editar"])))
    texts = {
        "en": {"one": "Read only for new jobs. When you changed it, 1 job was running here; it may keep editing until it finishes or "
                      "you stop it.",
               "two": "Read only for new jobs. When you changed it, up to 2 jobs were running here; they may keep editing until they "
                      "finish or you stop them.",
               "five": "Read only for new jobs. When you changed it, up to 5 jobs were running here; they may keep editing until they "
                       "finish or you stop them.",
               "unknown": "Read only for new jobs. If a job was running here when you changed it, it may keep editing until it finishes "
                          "or you stop it."},
        "es": {"one": "Solo lectura para los trabajos nuevos. Cuando lo cambiaste había 1 trabajo en marcha aquí; puede seguir editando "
                      "hasta que termine o lo detengas.",
               "two": "Solo lectura para los trabajos nuevos. Cuando lo cambiaste había hasta 2 trabajos en marcha aquí; pueden seguir "
                      "editando hasta que terminen o los detengas.",
               "five": "Solo lectura para los trabajos nuevos. Cuando lo cambiaste había hasta 5 trabajos en marcha aquí; pueden seguir "
                       "editando hasta que terminen o los detengas.",
               "unknown": "Solo lectura para los trabajos nuevos. Si había un trabajo en marcha aquí cuando lo cambiaste, puede seguir "
                          "editando hasta que termine o lo detengas."}}[language]
    assert out["none"]["text"] is None
    assert {name: out[name]["text"] for name in texts} == texts
    assert all(out[name]["role"] == "status" for name in texts) and not any(out[name]["elsewhere"] for name in cases)
    chat = "#new/exec/gui-executor-"
    assert out["one"]["links"] == [["Job 1", chat + "1" * 32]] and out["unknown"]["links"] == []
    assert out["two"]["links"] == [["Job 1", chat + "1" * 32]]                         # a task with no chat has no link
    assert [text for text, _ in out["five"]["links"]] == ["Job 1", "Job 2", "Job 3"]     # a few; the sentence has the count
    assert out["back"] == texts["two"]
    assert out["asked"] is False and out["refused"] == texts["two"] and out["granted"] is False


@needs_node
def test_can_edit_needs_the_persons_confirmation_and_goes_back_to_read_only_at_once():
    out = run_folder_scene(r"""
      const root = await mount("en");
      api.folders = [folder("fld-1", "site-web", { warnings: warn("framework_folder") })];
      await chooseRow(root, 1, "site-web");
      const start = calls.length;
      click(byClass(root, "ns-perm-pill"));
      await waitUntil(() => Boolean(byClass(root, "ns-folder-confirm")), 5000, "confirmation");
      const note = byClass(root, "ns-folder-confirm");
      const asked = { text: paragraphs(note), pill: pill(root),
        buttons: allElements(note).filter((node) => node.localName === "button").map((node) => node.textContent.trim()) };
      // «Keep read only» closes the note and decides nothing.
      click(buttonNamed(note, "Keep read only"));
      await waitUntil(() => !byClass(root, "ns-folder-confirm"), 5000, "note closed");
      click(byClass(root, "ns-perm-pill"));
      await waitUntil(() => Boolean(byClass(root, "ns-folder-confirm")), 5000, "confirmation again");
      click(buttonNamed(byClass(root, "ns-folder-confirm"), "Let agents edit site-web"));
      await waitUntil(() => pill(root) === "Can edit", 5000, "can edit");
      const granted = { pill: byClass(root, "ns-perm-pill").getAttribute("class"), where: byClass(root, "ns-where").textContent,
        note: Boolean(byClass(root, "ns-folder-confirm")) };
      const flow = folderCalls(start);
      const back = calls.length;
      click(byClass(root, "ns-perm-pill"));
      await waitUntil(() => pill(root) === "Read only", 5000, "back to read only");
      const backFlow = folderCalls(back);
      // A window without its approvals session: plain words, and the folder stays read only.
      api.routes["POST /gui/api/approvals/apr-1/challenge"] = () => refuse(409, "user_click_required",
        { cause: "missing_or_invalid_session" });
      click(byClass(root, "ns-perm-pill"));
      await waitUntil(() => Boolean(byClass(root, "ns-folder-confirm")), 5000, "third confirmation");
      click(buttonNamed(byClass(root, "ns-folder-confirm"), "Let agents edit site-web"));
      await waitUntil(() => Boolean(byClass(root, "ns-folder-error")), 5000, "refused write");
      const refused = { error: byClass(root, "ns-folder-error").textContent, pill: pill(root),
        writes: calls.filter((call) => call.method === "PATCH" && call.body?.permission === "write").length };
      console.log(JSON.stringify({ asked, flow, granted, backFlow, refused }));
      render(null, root);
    """)
    assert out["asked"] == {
        "text": ["Agents will be able to create, change and delete files inside site-web. "
                 "You can set it back to read only at any time for new jobs. "
                 "A job already running can keep editing until it finishes or you stop it.",
                 "An agent with write access here can change the framework, its data or the GUI token. "
                 "If you only need one project, register that folder instead."],
        "pill": "Read only", "buttons": ["Let agents edit site-web", "Keep read only"]}
    request = ["POST", "/gui/api/project-folders/fld-1/permission/request", {}]
    assert out["flow"] == [
        request, request,
        ["POST", "/gui/api/approvals/apr-1/challenge", {}],
        ["POST", "/gui/api/approvals/apr-1/decision", {"code": "one-use-code", "decision": "approve"}],
        ["PATCH", "/gui/api/project-folders/fld-1/permission", {"permission": "write", "approval_id": "apr-1"}],
    ]
    assert "write" in out["granted"]["pill"].split() and out["granted"]["note"] is False
    assert "Folder: site-web (groups this conversation; agents do not work in it)" in out["granted"]["where"]
    assert out["backFlow"] == [["PATCH", "/gui/api/project-folders/fld-1/permission", {"permission": "read"}]]
    assert out["refused"] == {"error": "This window has no approval session. Open the GUI again from its start link.",
                              "pill": "Read only", "writes": 1}


@needs_node
def test_an_unavailable_folder_blocks_sending_and_a_link_says_to_choose_the_real_folder():
    out = run_folder_scene(r"""
      const root = await mount("en", "advanced");   // UX-T07: this is the Coordinator's box (simple mode has no app or model to send with here)
      api.folders = [folder("fld-9", "old-drive", { path: "E:\\old-drive", available: false,
        unavailable_reason: "drive_or_folder_missing" })];
      await chooseRow(root, 1, "old-drive");
      // GUI5-T27: the start screen lists the folder's runs first; that read is not a send.
      await waitUntil(() => calls.some((call) => call.path.startsWith("/gui/api/sessions?folder_id=fld-9")), 5000, "folder sessions");
      type(root, "Tidy the notes");
      await pause();
      const before = calls.length;
      byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });
      byId(root, "ns-composer-input").emit("keydown", { key: "Enter" });
      await pause(60);
      const badge = byClass(root, "ns-perm-pill");
      const blocked = { badge: badge.localName + ":" + badge.textContent.trim(), send: byClass(root, "ns-send").disabled,
        note: byClass(root, "ns-folder-unavailable")?.textContent || "", sent: calls.slice(before).map((call) => call.path) };
      api.pick = () => refuse(409, "folder_link_forbidden");
      await openMenu(root);
      click(byClass(root, "ns-folder-choose"));
      await waitUntil(() => Boolean(byClass(root, "ns-folder-error")), 5000, "link refused");
      const link = { error: byClass(root, "ns-folder-error").textContent, label: label(root) };
      // The desktop app's own window answers in place of the server dialog.
      const posted = calls.filter((call) => call.path === "/gui/api/project-folders/pick").length;
      globalThis.multiagentDesktop = { pickFolder: async () => ({ cancelled: false, folder: folder("fld-5", "app-pick") }) };
      await openMenu(root);
      click(byClass(root, "ns-folder-choose"));
      await waitUntil(() => label(root) === "Folder: app-pick", 5000, "folder from the app window");
      const bridge = { posted: calls.filter((call) => call.path === "/gui/api/project-folders/pick").length - posted,
        error: Boolean(byClass(root, "ns-folder-error")), send: byClass(root, "ns-send").disabled };
      delete globalThis.multiagentDesktop;
      console.log(JSON.stringify({ blocked, link, bridge }));
      render(null, root);
    """)
    assert out["blocked"] == {
        "badge": "span:Unavailable", "send": True, "sent": [],
        "note": "old-drive cannot be reached now: its drive or folder is missing. Connect it, or choose another folder."}
    assert out["link"] == {"error": "This path is a link or junction. Choose the real folder instead.",
                           "label": "Folder: old-drive"}
    assert out["bridge"] == {"posted": 0, "error": False, "send": False}


@needs_node
def test_the_executor_session_launches_in_the_chosen_folder():
    out = run_folder_scene(r"""
      api.connections = [{ id: "codex_cli", enabled: true, available: true }];
      api.executors = [{ executor_id: "codex_cli", available: true, models: ["gpt-test"], efforts: [] }];
      api.routes["POST /gui/api/executors/launch"] = () => reply({ task_id: "task-1", launch: { outcome: "started" },
        status: { task: { state: "submitted", status: "queued", sessions: [], attempts: [] } } });
      const root = await mount("en");
      await waitUntil(() => Boolean(byId(root, "ns-executor-trigger")), 5000, "executor session");   // UX-T07: simple opens on the app
      // GUI5-T36: Codex is a row of the executor menu; its model is a radio in the panel the row opens.
      const radio = () => allElements(root).find((node) => node.getAttribute?.("data-executor") === "codex_cli");
      const codexModel = () => allElements(root).find((node) => node.getAttribute?.("data-kind") === "model"
        && node.getAttribute("data-value") === "gpt-test");
      await waitUntil(() => radio() && radio().getAttribute("aria-disabled") !== "true", 5000, "Codex can be chosen");
      click(radio());
      await waitUntil(() => Boolean(codexModel()), 5000, "Codex's models");
      click(codexModel());
      await waitUntil(() => byId(root, "ns-executor-trigger").textContent.includes("gpt-test"), 5000, "model");
      type(root, "Fix the page title");
      await pause();
      const submit = () => byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });
      const row = (name) => {
        const term = allElements(byClass(root, "ns-confirm")).find((node) => node.localName === "dt" && node.textContent === name);
        return term ? term.parentNode.childNodes.find((node) => node.localName === "dd") : null;
      };
      // GUI5-T38: without a folder (and nothing else that asks) «↑» would launch at once; «Where» names the folder first.
      const noFolder = byClass(root, "ns-where-line").textContent;
      api.folders = [folder("fld-1", "site-web", { permission: "write" })];
      await chooseRow(root, 1, "site-web");
      const chosenPill = pill(root);
      submit();
      await waitUntil(() => Boolean(byClass(root, "ns-confirm")), 5000, "confirmation with the folder");
      const withFolder = { text: row("Folder").textContent, title: row("Folder").getAttribute("title") };
      click(buttonNamed(byClass(root, "ns-confirm"), "Approve and launch"));
      await waitUntil(() => calls.some((call) => call.path === "/gui/api/executors/launch"), 5000, "launch");
      const launch = calls.find((call) => call.path === "/gui/api/executors/launch").body;
      console.log(JSON.stringify({ noFolder, chosenPill, withFolder, launch }));
      render(null, root);
    """)
    assert out["noFolder"].endswith("Folder: none (a new one for this task)")
    assert out["chosenPill"] == "Can edit"
    assert out["withFolder"]["text"].startswith("site-web (Can edit)") and SITE in out["withFolder"]["text"]
    assert out["withFolder"]["title"] == SITE
    launch = dict(out["launch"])
    assert re.fullmatch(r"[0-9a-f]{32}", launch.pop("launch_ref"))       # GUI5-T39a: the launch's name, nothing else new
    assert launch == {"task": "Fix the page title", "executor_id": "codex_cli", "model": "gpt-test", "effort": None,
                      "confirmed": True, "folder_id": "fld-1"}


@needs_node
def test_a_single_session_run_is_linked_to_the_chosen_folder_but_its_preview_is_not():
    out = run_folder_scene(r"""
      api.connections = [{ id: "ollama", enabled: true, available: true }];
      api.routes["POST /gui/api/runs/preview"] = () => reply({ routing: { steps: [{ step_id: "answer", model_options: ["local_default"] }],
        catalog_models: [{ id: "local_default", provider: "ollama" }] }, steps: [], missing_inputs: [], empty_optional_inputs: [] });
      api.routes["POST /gui/api/runs"] = () => reply({ id: "run-1" });
      const root = await mount("en");
      await chooseMode(root, "single");
      await waitUntil(() => allElements(byId(root, "ns-single-model") || root).some((node) =>
        node.localName === "option" && node.value === "local_default"), 5000, "local model");
      const model = byId(root, "ns-single-model");
      model.value = "local_default";
      model.emit("change", { target: model, currentTarget: model });
      api.folders = [folder("fld-1", "site-web")];
      await chooseRow(root, 1, "site-web");
      type(root, "Write a summary");
      await pause();
      byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });   // GUI5-T30: the box's ↑ (or Enter)
      await waitUntil(() => Boolean(byClass(root, "ns-confirm")), 5000, "confirmation");
      const summary = paragraphs(byClass(root, "ns-confirm"));
      windowListeners.get("hashchange")?.clear();     // the run thread is not part of this test
      click(buttonNamed(byClass(root, "ns-confirm"), "Launch"));
      await waitUntil(() => calls.some((call) => call.method === "POST" && call.path === "/gui/api/runs"), 5000, "run created");
      const previews = calls.filter((call) => call.path === "/gui/api/runs/preview").map((call) => Object.keys(call.body));
      const created = calls.find((call) => call.method === "POST" && call.path === "/gui/api/runs").body;
      console.log(JSON.stringify({ summary, previews, created }));
      render(null, root);
    """)
    assert "Folder: site-web (groups this conversation; agents do not work in it)" in out["summary"]
    assert out["previews"] and not [keys for keys in out["previews"] if "folder_id" in keys]
    assert out["created"]["folder_id"] == "fld-1" and out["created"]["inputs"] == {"task": "Write a summary"}


@needs_node
def test_folder_model_helpers_never_show_a_code():
    uri = json.dumps((JS / "new-session-model.js").as_uri())
    i18n = json.dumps((JS / "i18n.js").as_uri())
    script = f"""
      const {{ setLanguage }} = await import({i18n});
      const m = await import({uri});
      setLanguage("en");
      const folder = {{ id: "fld-1", name: "site", path: "D:\\\\Work\\\\site", permission: "read", available: true,
        warnings: [{{ code: "wide_folder" }}, {{ code: "wide_folder" }}, {{ code: "something_new" }}] }};
      const error = (reason, extra = {{}}) => ({{ status: 409, code: "invalid_state", details: {{ reason, ...extra }} }});
      console.log(JSON.stringify({{
        lines: m.folderWarningLines(folder), none: m.folderWarningLines(null),
        body: m.withFolder({{ workflow_id: "x" }}, folder), plain: m.withFolder({{ workflow_id: "x" }}, null),
        errors: ["folder_link_forbidden", "folder_unavailable", "folder_invalid", "desktop_dialog_unavailable",
          "dialog_already_open", "workdir_conflict", "person_required"].map((reason) => m.folderErrorText(error(reason))),
        expired: m.folderErrorText(error("user_click_required", {{ cause: "invalid_or_expired_code" }})),
        missing: m.folderErrorText({{ status: 404, code: "not_found", details: {{ folder_id: "fld-1" }} }}),
        other: m.folderErrorText(error("something_else")),
      }}));
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert out["lines"] == [WARNINGS["en"]["wide_folder"]] and out["none"] == []
    assert out["body"] == {"workflow_id": "x", "folder_id": "fld-1"} and out["plain"] == {"workflow_id": "x"}
    assert all(text and "_" not in text for text in out["errors"]), out["errors"]
    assert out["errors"][0] == "This path is a link or junction. Choose the real folder instead."
    assert out["expired"] and out["missing"] and out["other"] is None


SINGLE_MODEL_SETUP = r"""
      api.connections = [{ id: "ollama", enabled: true, available: true }, { id: "codex_cli", enabled: true, available: true }];
      api.executors = [{ executor_id: "codex_cli", available: true, models: ["gpt-test"], efforts: [] }];
      api.routes["POST /gui/api/runs/preview"] = () => reply({ routing: { steps: [{ step_id: "answer", model_options: ["local_default"] }],
        catalog_models: [{ id: "local_default", provider: "ollama" }] }, steps: [], missing_inputs: [], empty_optional_inputs: [] });
      const root = await mount("en");
      await chooseMode(root, "single");
      await waitUntil(() => allElements(byId(root, "ns-single-model") || root).some((node) =>
        node.localName === "option" && node.value === "local_default"), 5000, "local model");
      const model = byId(root, "ns-single-model");
      model.value = "local_default";
      model.emit("change", { target: model, currentTarget: model });
"""


@needs_node
def test_a_folder_that_became_a_link_says_so_and_blocks_the_single_and_executor_sessions():
    # A registered folder whose path is now a link is listed as unavailable with that reason: the note names the link
    # (never «its drive is missing») and neither the single session nor the executor session can go on.
    out = run_folder_scene(SINGLE_MODEL_SETUP + r"""
      api.folders = [folder("fld-8", "linked", { available: false, unavailable_reason: "folder_link_forbidden" })];
      await chooseRow(root, 1, "linked");
      type(root, "Write a summary");
      await pause();
      const before = calls.length;
      const review = byClass(root, "ns-send");     // GUI5-T30: the box's ↑ opens the review
      const single = { note: byClass(root, "ns-folder-unavailable")?.textContent || "", review: review.disabled };
      byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });
      await pause(60);
      single.confirm = Boolean(byClass(root, "ns-confirm"));
      single.runs = calls.slice(before).filter((call) => call.path === "/gui/api/runs").length;
      click(byClass(root, "ns-plus"));
      await waitUntil(() => Boolean(buttonNamed(root, "Use an app")), 5000, "executor entry");   // UX-T07: plain name in simple mode
      click(buttonNamed(root, "Use an app"));
      // GUI5-T36: Codex is a row of the executor menu; its model is a radio in the panel the row opens.
      const radio = () => allElements(root).find((node) => node.getAttribute?.("data-executor") === "codex_cli");
      const codexModel = () => allElements(root).find((node) => node.getAttribute?.("data-kind") === "model"
        && node.getAttribute("data-value") === "gpt-test");
      await waitUntil(() => radio() && radio().getAttribute("aria-disabled") !== "true", 5000, "Codex can be chosen");
      click(radio());
      await waitUntil(() => Boolean(codexModel()), 5000, "Codex's models");
      click(codexModel());
      await waitUntil(() => byId(root, "ns-executor-trigger").textContent.includes("gpt-test"), 5000, "model");
      type(root, "Fix the page title");
      await pause();
      byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });
      await pause(60);
      const executor = { note: byClass(root, "ns-folder-unavailable")?.textContent || "", confirm: Boolean(byClass(root, "ns-confirm")),
        send: byClass(root, "ns-send")?.disabled ?? null, launched: calls.some((call) => call.path === "/gui/api/executors/launch") };
      console.log(JSON.stringify({ single, executor }));
      render(null, root);
    """)
    link = "This path is a link or junction. Choose the real folder instead."
    assert out["single"] == {"note": link, "review": True, "confirm": False, "runs": 0}
    assert out["executor"] == {"note": link, "confirm": False, "send": True, "launched": False}


@needs_node
def test_a_folder_removed_before_a_single_session_launch_reads_in_plain_words():
    out = run_folder_scene(SINGLE_MODEL_SETUP + r"""
      api.routes["POST /gui/api/runs"] = () => refuse(404, "not_found", { folder_id: "fld-1" });
      api.folders = [folder("fld-1", "site-web")];
      await chooseRow(root, 1, "site-web");
      type(root, "Write a summary");
      await pause();
      byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });   // GUI5-T30: the box's ↑ (or Enter)
      await waitUntil(() => Boolean(byClass(root, "ns-confirm")), 5000, "confirmation");
      windowListeners.get("hashchange")?.clear();
      click(buttonNamed(byClass(root, "ns-confirm"), "Launch"));
      const shown = () => allElements(root).filter((node) => hasClass(node, "message") && hasClass(node, "error"))
        .map((node) => node.textContent);
      await waitUntil(() => shown().length > 0, 5000, "launch refused");
      console.log(JSON.stringify({ errors: shown() }));
      render(null, root);
    """)
    assert out["errors"] == ["This folder is no longer in the list. Choose it again."]
