# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T27: localized folder picker title across server, browser, and desktop window."""
from __future__ import annotations

import ctypes
import json
import shutil
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.gui import STATIC_DIR, desktop, desktop_picker
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices, ServiceError
from tests.test_gui_desktop import FakeServer, FakeWebview, ORIGIN, PORT, bearer
from tests.test_gui_project_folders import FakeDialog, FakeOle32, FakeUser32, run_folder_scene
from tests.test_project_folders import _make_settings
from tests.test_ses_t06 import CHAT, FOLDER, SERVER_HINT, run_node as run_sessions_node
from tests.test_ux_t11 import BASIC, run_scene as run_sidebar_scene

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="COM folder dialog exists only on Windows")


class TitleRecordingDialog(FakeDialog):
    """COM ``IFileOpenDialog`` double that records the title passed to ``SetTitle`` (slot 17)."""

    def __init__(self, events: list):
        super().__init__(events)
        cb = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)(self._set_title)
        self._callbacks[17] = cb
        self._vtable[17] = ctypes.cast(cb, ctypes.c_void_p).value

    def _set_title(self, this, title):
        self.events.append(("title", title))
        return 0


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = _make_settings(tmp_path)
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    app = create_app(services=services)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    picked: dict[str, str | None] = {"value": str(workspace)}
    seen_titles: list[str] = []

    def fake_picker(*, title: str = "") -> str | None:
        seen_titles.append(title)
        return picked["value"]

    app.state.folder_picker = fake_picker
    monkeypatch.setattr(desktop_picker, "folder_picker", fake_picker)

    with TestClient(app, base_url="http://localhost") as client:
        yield SimpleNamespace(
            tmp=tmp_path,
            settings=settings,
            services=services,
            app=app,
            client=client,
            auth={"Authorization": f"Bearer {token}"},
            workspace=workspace,
            picked=picked,
            seen_titles=seen_titles,
        )
    services.runs.close()


# -------- server API and ProjectFolderServices.pick --------

def test_pick_accepts_optional_language_and_chooses_fixed_title(env):
    r_default = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert r_default.status_code == 200, r_default.text
    r_none = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={"language": None})
    assert r_none.status_code == 200, r_none.text
    r_en = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={"language": "en"})
    assert r_en.status_code == 200, r_en.text
    r_es = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={"language": "es"})
    assert r_es.status_code == 200, r_es.text

    assert env.seen_titles == [
        "Select project folder",
        "Select project folder",
        "Select project folder",
        "Elige la carpeta del proyecto",
    ]

    direct_titles: list[str] = []

    def direct_picker(*, title: str = "") -> str:
        direct_titles.append(title)
        return str(env.workspace)

    assert env.services.project_folders.pick(picker=direct_picker)["cancelled"] is False
    assert env.services.project_folders.pick(picker=direct_picker, language="en")["cancelled"] is False
    assert env.services.project_folders.pick(picker=direct_picker, language="es")["cancelled"] is False
    assert direct_titles == [
        "Select project folder",
        "Select project folder",
        "Elige la carpeta del proyecto",
    ]


@pytest.mark.parametrize("payload", [
    {"language": "fr"},
    {"language": ""},
    {"language": "ES"},
    {"language": "es-MX"},
    {"language": 123},
    {"title": "Custom title"},
    {"language": "es", "title": "Override title"},
    {"language": "es", "path": "C:/evil"},
])
def test_pick_rejects_invalid_language_and_free_text_with_422(env, payload):
    resp = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json=payload)
    assert resp.status_code == 422, resp.text
    assert env.seen_titles == []
    assert not (env.settings.local_dir / "carpetas-proyecto.json").exists()


def test_service_pick_rejects_invalid_language_without_opening_picker(env):
    with pytest.raises(ServiceError) as exc:
        env.services.project_folders.pick(picker=lambda **_: pytest.fail("picker opened"), language="fr")
    assert exc.value.status == 422
    assert exc.value.details["reason"] == "language_invalid"
    assert not (env.settings.local_dir / "carpetas-proyecto.json").exists()


def test_pick_cancel_in_spanish_saves_nothing(env):
    store_file = env.settings.local_dir / "carpetas-proyecto.json"
    env.picked["value"] = None
    cancelled = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={"language": "es"})
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json() == {"cancelled": True, "folder": None}
    assert env.seen_titles == ["Elige la carpeta del proyecto"]
    assert not store_file.exists()

    # Cancel after an existing folder leaves stored folders untouched.
    existing = env.workspace / "existing"
    existing.mkdir()
    env.picked["value"] = str(existing)
    assert env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={"language": "es"}).status_code == 200
    before_text = store_file.read_text(encoding="utf-8")

    env.picked["value"] = None
    cancelled_again = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={"language": "es"})
    assert cancelled_again.status_code == 200
    assert cancelled_again.json() == {"cancelled": True, "folder": None}
    assert store_file.read_text(encoding="utf-8") == before_text


@windows_only
def test_windows_com_dialog_and_desktop_window_receive_spanish_title(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    events: list = []
    monkeypatch.setattr(desktop_picker, "_is_interactive_desktop", lambda: True)
    monkeypatch.setattr(desktop_picker, "_user32", lambda: FakeUser32(events))
    monkeypatch.setattr(desktop_picker, "_ole32", lambda: FakeOle32(events, TitleRecordingDialog(events)))

    settings = _make_settings(tmp_path)
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    app = create_app(services=services)
    try:
        # Browser mode: COM IFileOpenDialog receives the Spanish title and cancel saves nothing.
        with TestClient(app, base_url="http://localhost") as client:
            resp = client.post("/gui/api/project-folders/pick", headers=bearer(token), json={"language": "es"})
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"cancelled": True, "folder": None}
        assert ("title", "Elige la carpeta del proyecto") in events
        assert not (settings.local_dir / "carpetas-proyecto.json").exists()

        # Desktop app window (pywebview COM dialog): Spanish and default titles reach COM SetTitle.
        events.clear()
        monkeypatch.setattr(desktop, "ServerThread", FakeServer)
        seen: dict[str, object] = {}

        def page(window):
            with TestClient(app, base_url=ORIGIN) as client:
                r_es = client.post("/gui/api/project-folders/pick", headers=bearer(token), json={"language": "es"})
                r_def = client.post("/gui/api/project-folders/pick", headers=bearer(token), json={})
                seen["es"] = (r_es.status_code, r_es.json())
                seen["default"] = (r_def.status_code, r_def.json())

        outcome = desktop.run_window(
            app,
            host="127.0.0.1",
            port=PORT,
            base_url=ORIGIN + "/gui/",
            token=token,
            approval="code",
            webview=FakeWebview(page),
            storage_dir=tmp_path / "profile",
            browser_url="unused",
            open_browser=lambda url: pytest.fail("browser should not open"),
        )
        assert outcome == "window"
        assert seen["es"] == (200, {"cancelled": True, "folder": None})
        assert seen["default"] == (200, {"cancelled": True, "folder": None})
        assert [item[1] for item in events if item[0] == "title"] == [
            "Elige la carpeta del proyecto",
            "Select project folder",
        ]
        assert not (settings.local_dir / "carpetas-proyecto.json").exists()
    finally:
        desktop_picker.allow_dialogs()
        services.runs.close()


# -------- frontend callers (new-session.js, sessions.js, sidebar.js) --------

@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
def test_new_session_both_pick_callers_send_language_and_cancel_leaves_nothing(lang: str):
    out = run_folder_scene(f"""
      const lang = {json.dumps(lang)};
      const root = await mount(lang, "advanced");
      await waitUntil(() => Boolean(byClass(root, "ns-folders-choose")), 5000, "recent folders choose");

      // 1. Folder bar in browser mode (controlled promise so busy state completes cleanly).
      let settlePick = null;
      api.pick = () => new Promise((resolve) => {{ settlePick = resolve; }});
      await openMenu(root);
      click(byClass(root, "ns-folder-choose"));
      await waitUntil(() => settlePick && byClass(root, "ns-folder-choose").disabled, 5000, "bar browser busy");
      settlePick(reply({{ cancelled: true, folder: null }}));
      settlePick = null;
      await waitUntil(() => !byClass(root, "ns-folder-choose").disabled, 5000, "bar browser ready");
      const barBrowserBody = calls.filter((c) => c.path === "/gui/api/project-folders/pick").map((c) => c.body);

      // 2. Start screen RecentFolders in browser mode.
      const beforeStartBrowser = calls.filter((c) => c.path === "/gui/api/project-folders/pick").length;
      click(byClass(root, "ns-folders-choose"));
      await waitUntil(() => settlePick && byClass(root, "ns-folders-choose").disabled, 5000, "start browser busy");
      settlePick(reply({{ cancelled: true, folder: null }}));
      settlePick = null;
      await waitUntil(() => !byClass(root, "ns-folders-choose").disabled, 5000, "start browser ready");
      const startBrowserBody = calls.filter((c) => c.path === "/gui/api/project-folders/pick")
        .slice(beforeStartBrowser).map((c) => c.body);

      // 3. Desktop app window (multiagentDesktop.pickFolder) in both places; cancel keeps no folder.
      const desktopArgs = [];
      let settleDesktop = null;
      const postsBeforeDesktop = calls.filter((c) => c.path === "/gui/api/project-folders/pick").length;
      globalThis.multiagentDesktop = {{
        pickFolder: (...args) => new Promise((resolve) => {{
          desktopArgs.push(args);
          settleDesktop = resolve;
        }}),
      }};
      await openMenu(root);
      click(byClass(root, "ns-folder-choose"));
      await waitUntil(() => settleDesktop && byClass(root, "ns-folder-choose").disabled, 5000, "bar desktop busy");
      settleDesktop({{ cancelled: true, folder: null }});
      settleDesktop = null;
      await waitUntil(() => !byClass(root, "ns-folder-choose").disabled, 5000, "bar desktop ready");

      click(byClass(root, "ns-folders-choose"));
      await waitUntil(() => settleDesktop && byClass(root, "ns-folders-choose").disabled, 5000, "start desktop busy");
      settleDesktop({{ cancelled: true, folder: null }});
      settleDesktop = null;
      await waitUntil(() => !byClass(root, "ns-folders-choose").disabled, 5000, "start desktop ready");
      delete globalThis.multiagentDesktop;

      const postsAfterDesktop = calls.filter((c) => c.path === "/gui/api/project-folders/pick").length;
      console.log(JSON.stringify({{
        barBrowserBody,
        startBrowserBody,
        desktopArgs,
        desktopPosts: postsAfterDesktop - postsBeforeDesktop,
        selectedWhere: byClass(root, "ns-where").textContent,
      }}));
      render(null, root);
    """)
    expected = {"language": lang}
    assert out["barBrowserBody"] == [expected]
    assert out["startBrowserBody"] == [expected]
    assert out["desktopArgs"] == [[expected], [expected]]
    assert out["desktopPosts"] == 0
    assert "site-web" not in out["selectedWhere"]


@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
def test_sessions_folder_pick_sends_language_and_cancel_leaves_nothing(lang: str):
    out = run_sessions_node(f"""
      const tidy = (value) => value.replace(/\\s+/g, " ").trim();
      const reply = (payload, status = 200) => ({{ ok: status < 400, status, json: async () => payload }});
      const finish = (value) => process.stdout.write(JSON.stringify(value) + "\\n", () => process.exit(0));
      const {{ render, html }} = await import(__PREACT__);
      const {{ setLanguage, t }} = await import(__I18N__);
      const {{ setCurrentMode }} = await import(__MODE__);
      const {{ Sessions }} = await import(__SESSIONS__);
      const lang = {json.dumps(lang)};
      setLanguage(lang);
      setCurrentMode("simple");
      const pickCalls = [];
      let settlePick = null;
      let sessionReads = 0;
      globalThis.fetch = async (path, options = {{}}) => {{
        const url = String(path);
        const method = options.method || "GET";
        const body = options.body ? JSON.parse(options.body) : undefined;
        if (url.startsWith("/gui/api/sessions")) {{
          sessionReads += 1;
          return reply({{ sessions: [], next_cursor: null, warnings: ["no_allowed_roots"], hint: {json.dumps(SERVER_HINT)} }});
        }}
        if (url === "/gui/api/project-folders/pick" && method === "POST") {{
          pickCalls.push(body);
          return new Promise((resolve) => {{ settlePick = resolve; }});
        }}
        return reply({{}});
      }};
      const root = document.createElement("div");
      document.body.appendChild(root);
      render(html`<${{Sessions}} token="fake" route=${{{{ section: "sessions", id: null }}}} active=${{true}} mode="simple" />`, root);
      const chooseLabel = t("sessions.roots_choose");
      const button = () => allElements(root).find((n) => n.localName === "button" && n.textContent === chooseLabel) || null;
      await waitUntil(button, 5000, "sessions choose button");

      button().emit("click");
      await waitUntil(() => settlePick !== null, 5000, "browser pick opened");
      settlePick(reply({{ cancelled: true, folder: null }}));
      settlePick = null;
      await waitUntil(() => button() && !button().disabled, 5000, "browser pick done");

      const desktopArgs = [];
      let settleDesktop = null;
      globalThis.multiagentDesktop = {{
        pickFolder: (...args) => new Promise((resolve) => {{
          desktopArgs.push(args);
          settleDesktop = resolve;
        }}),
      }};
      button().emit("click");
      await waitUntil(() => settleDesktop !== null, 5000, "desktop pick opened");
      settleDesktop({{ cancelled: true, folder: null }});
      settleDesktop = null;
      await waitUntil(() => button() && !button().disabled, 5000, "desktop pick done");
      delete globalThis.multiagentDesktop;

      finish({{
        pickCalls,
        desktopArgs,
        sessionReads,
        rows: allElements(root).filter((n) => hasClass(n, "session-row")).length,
        text: tidy(root.textContent),
      }});
    """)
    expected = {"language": lang}
    assert out["pickCalls"] == [expected]
    assert out["desktopArgs"] == [[expected]]
    assert out["rows"] == 0
    assert out["sessionReads"] == 1


@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
def test_sidebar_projects_plus_sends_language_and_cancel_leaves_nothing(lang: str):
    out = run_sidebar_scene(f"""
      const until = async (done, ms = 3000) => {{
        const end = Date.now() + ms;
        while (Date.now() < end) {{ if (done()) return true; await new Promise((resolve) => setTimeout(resolve, 10)); }}
        return false;
      }};
      await settle();
      const plus = () => one("side-mini", section("folders"));
      const beforeGroups = hist().groups.length;
      const pickCalls = [];
      let settlePick = null;
      const baseFetch = globalThis.fetch;
      globalThis.fetch = async (path, options = {{}}) => {{
        if (String(path) === "/gui/api/project-folders/pick" && (options.method || "GET") === "POST") {{
          pickCalls.push(options.body ? JSON.parse(options.body) : undefined);
          return new Promise((resolve) => {{ settlePick = resolve; }});
        }}
        return baseFetch(path, options);
      }};

      click(plus());
      await until(() => settlePick !== null && plus().disabled);
      settlePick({{ ok: true, status: 200, json: async () => ({{ cancelled: true, folder: null }}) }});
      settlePick = null;
      await until(() => !plus().disabled);

      const desktopArgs = [];
      let settleDesktop = null;
      globalThis.multiagentDesktop = {{
        pickFolder: (...args) => new Promise((resolve) => {{
          desktopArgs.push(args);
          settleDesktop = resolve;
        }}),
      }};
      click(plus());
      await until(() => settleDesktop !== null && plus().disabled);
      settleDesktop({{ cancelled: true, folder: null }});
      settleDesktop = null;
      await until(() => !plus().disabled);
      delete globalThis.multiagentDesktop;

      console.log(JSON.stringify({{
        pickCalls,
        desktopArgs,
        sameGroups: hist().groups.length === beforeGroups,
      }}));
    """, data=BASIC, lang=lang)
    expected = {"language": lang}
    assert out["pickCalls"] == [expected]
    assert out["desktopArgs"] == [[expected]]
    assert out["sameGroups"] is True
