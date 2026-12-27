# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""VOF-T01: the read-only Offices view, its scene model, and GUI routes."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from multiagent.services.errors import ServiceError

EXT = STATIC_DIR / "extensions" / "offices"
JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

OFFICE = {
    "id": "demo",
    "name": "Demo",
    "state": "ok",
    "areas": [{"id": "one"}, {"id": "two"}],
}
DETAIL = {**OFFICE, "version": "1", "orchestrator": {"name": "Coordinator"}}
REQUIREMENTS = {
    "office": "demo",
    "areas": [
        {"id": "one", "text": "Lo puedes cubrir con A o con B"},
        {"id": "two", "text": "Te falta un agente que pueda trabajar con archivos"},
    ],
}
SCENE = {
    "schema": "maf.office-scene/1",
    "office": {"id": "demo", "name": "Demo", "state": "ok"},
    "orchestrator": {"state": "idle", "label": "Libre", "plan": None},
    "areas": [],
    "truncated": False,
}


def run_node(script: str):
    script = f"""
      const mafUi = await import({json.dumps((STATIC_DIR / "js" / "i18n.js").as_uri())});
      await import({json.dumps((EXT / "i18n.js").as_uri())});
      mafUi.setLanguage("es");
      {script}
    """
    script = re.sub(
        r'(?m)^(\s*)import\s+(\{[^}]*\})\s+from\s+("[^"]*/extensions/offices/(?:import-)?model\.js");',
        r"\1const \2 = await import(\3);",
        script,
    )
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def file_url(path: Path) -> str:
    return json.dumps(path.as_uri())


class OfficeStub:
    def list(self):
        return [OFFICE]

    def example_available(self):
        return False

    def get(self, office_id):
        if office_id != "demo":
            raise ServiceError("invalid_state", "not installed", status=409,
                               details={"reason": "office_not_installed"})
        return DETAIL

    def requirements(self, office_id):
        if office_id != "demo":
            raise ServiceError("invalid_state", "not installed", status=409,
                               details={"reason": "office_not_installed"})
        return REQUIREMENTS

    def scene(self, office_id):
        if office_id != "demo":
            raise ServiceError("invalid_state", "not installed", status=409,
                               details={"reason": "office_not_installed"})
        return SCENE

    def source_update_status(self, office_id):
        return {"tracked": False, "available": False, "changed": False}


@pytest.fixture
def env(tmp_path):
    settings = Settings(
        _env_file=None,
        local_dir=tmp_path / "local",
        worker_enabled=False,
        mock_mode=True,
        gemini_api_key="",
        openai_api_key="",
        openai_enabled=False,
        gui_token_file=tmp_path / "gui-token",
    )
    services = ApplicationServices.create(settings, dry_run=True)
    services.offices = OfficeStub()
    token = ensure_token(settings.gui_token_file)
    with TestClient(create_app(services=services), base_url="http://127.0.0.1") as client:
        yield SimpleNamespace(client=client, services=services, token=token)
    services.runs.close()


def headers(env):
    return {"Authorization": f"Bearer {env.token}"}


def get(env, path, **kwargs):
    return env.client.get("/gui/api" + path, headers=headers(env), **kwargs)


@needs_node
def test_registered_in_both_modes():
    out = run_node(f"""
      import {{ loadExtensions, registeredViews, registeredHelp }} from {file_url(JS / "extensions.js")};
      import {{ visibleIn }} from {file_url(JS / "gui-mode.js")};
      const report = await loadExtensions({{
        fetchManifest: async () => ({{ extensions: [{{ id: "offices", script: "/gui/static/extensions/offices/index.js",
          style: "/gui/static/extensions/offices/style.css" }}] }}),
        importModule: () => import({file_url(EXT / "index.js")}),
        addStylesheet: async () => {{}},
      }});
      const view = registeredViews().find((item) => item.id === "offices");
      console.log(JSON.stringify({{
        failed: report.failed,
        view: view && {{ id: view.id, label: view.label, topic: view.topic, order: view.order,
          group: view.group, icon: view.icon, mode: view.mode,
          simple: visibleIn(view, "simple"), advanced: visibleIn(view, "advanced") }},
        help: ["offices.view", "offices.plan", "offices.member_state", "offices.degraded", "offices.declared", "offices.levels"]
          .every((key) => registeredHelp(key)),
      }}));
    """)
    assert out == {
        "failed": [],
        "view": {
            "id": "offices",
            "label": "Oficinas",
            "topic": "offices.view",
            "order": 30,
            "group": "primary",
            "icon": "building",
            "mode": "simple",
            "simple": True,
            "advanced": True,
        },
        "help": True,
    }


@needs_node
def test_office_rows_from_a_scene():
    out = run_node(f"""
      import {{ officeRows, memberLine }} from {file_url(EXT / "model.js")};
      const scene = {{
        orchestrator: {{ state: "idle", label: "Libre" }},
        areas: [
          {{ id: "one", name: "Área uno", state: "idle", label: "Libre", data_class: "non_sensitive",
            members: [{{ id: "agent", kind: "agent", name: "local_default", worker: "—", label: "Libre" }}] }},
          {{ id: "two", name: "Área dos", state: "idle", label: "Libre", data_class: null,
            members: [{{ id: "person", kind: "person", name: "Responsable", label: "Libre" }}] }},
        ],
      }};
      const requirements = {{ areas: [
        {{ id: "one", text: "Lo puedes cubrir con A o con B" }},
        {{ id: "two", text: "Te falta un agente que pueda trabajar con archivos" }},
      ] }};
      const rows = officeRows(scene, requirements);
      console.log(JSON.stringify({{
        rows: rows.map((row) => [row.kind, row.name, row.label, row.line || "", row.requirementText || ""]),
        agent: memberLine({{ kind: "agent", name: "local_default" }}),
        person: memberLine({{ kind: "person", name: "Responsable" }}),
      }}));
    """)
    assert out == {
        "rows": [
            ["orchestrator", "Coordinación", "Sin trabajo ahora", "", ""],
            ["area", "Área uno", "Sin trabajo ahora", "", "Lo puedes cubrir con A o con B"],
            ["member", "local_default", "Sin trabajo ahora", "Modelo: local_default", ""],
            ["area", "Área dos", "Sin trabajo ahora", "", "Te falta un agente que pueda trabajar con archivos"],
            ["member", "Responsable", "Sin trabajo ahora", "persona: Responsable", ""],
        ],
        "agent": "Modelo: local_default",
        "person": "persona: Responsable",
    }


@needs_node
def test_level_text():
    out = run_node(f"""
      import {{ LEVEL_TEXT, levelText }} from {file_url(EXT / "model.js")};
      console.log(JSON.stringify({{
        restricted: LEVEL_TEXT.restricted,
        none: levelText(null),
        normal: levelText("non_sensitive"),
      }}));
    """)
    assert out == {"restricted": "Solo local", "none": "Sin nivel", "normal": "Normal"}


@needs_node
def test_office_header_follows_its_areas():
    out = run_node(f"""
      import {{ officeWorks }} from {file_url(EXT / "model.js")};
      const waiting = {{ areas: [{{ id: "menu", degraded: [{{ code: "team_not_approved" }}] }}, {{ id: "notices", degraded: [] }}] }};
      const fine = {{ areas: [{{ id: "menu", degraded: [] }}] }};
      console.log(JSON.stringify({{
        waiting: officeWorks({{ state: "ok" }}, waiting),
        fine: officeWorks({{ state: "ok" }}, fine),
        broken: officeWorks({{ state: "degraded" }}, fine),
        no_scene_yet: officeWorks({{ state: "ok" }}, null),
      }}));
    """)
    assert out == {"waiting": False, "fine": True, "broken": False, "no_scene_yet": True}


@needs_node
def test_degraded_actions():
    out = run_node(f"""
      import {{ degradedAction }} from {file_url(EXT / "model.js")};
      const entries = [
        {{ code: "team_not_approved", fix: {{ label: "Aprobar equipo", href: "#new/team/v-1", action: null }} }},
        {{ code: "requirement_missing", fix: {{ label: "Conectar un agente", href: "#apps", action: null }} }},
        {{ code: "installed_bundle_changed", fix: {{ label: "Reimportar la oficina", href: null, action: "reimport" }} }},
      ];
      console.log(JSON.stringify(entries.map(degradedAction)));
    """)
    assert out == [
        {"label": "Revisar y aprobar", "href": "#new/team/v-1", "action": None},
        {"label": "Conectar una app", "href": "#apps", "action": None},
        {"label": "Reimportar la oficina", "href": None, "action": "reimport"},
    ]


@needs_node
def test_permissions_say_declared():
    out = run_node(f"""
      import {{ declaredPermissionText }} from {file_url(EXT / "model.js")};
      console.log(JSON.stringify(declaredPermissionText({{ roles: [{{ permissions: ["read", "write"] }}] }})));
    """)
    assert "declarado" in out
    assert "garantizado" not in out


@needs_node
def test_empty_state():
    out = run_node(f"""
      import {{ EMPTY_TEXT, sceneTargets }} from {file_url(EXT / "model.js")};
      console.log(JSON.stringify({{ text: EMPTY_TEXT(), targets: sceneTargets([]), noList: sceneTargets(null) }}));
    """)
    assert out == {"text": "Todavía no tienes oficinas", "targets": [], "noList": []}


@needs_node
def test_polls_every_4_seconds_and_keeps_the_last_scene_on_failure():
    out = run_node(f"""
      import {{ createScenePoller, OFFLINE_TEXT, POLL_MS }} from {file_url(EXT / "model.js")};
      let callback;
      let interval;
      let cleared = 0;
      let calls = 0;
      let last = null;
      let notice = "";
      const answers = [{{ name: "first" }}, new Error("offline"), {{ name: "after-stop" }}];
      const poller = createScenePoller({{
        fetchScene: async () => {{
          calls += 1;
          const value = answers.shift();
          if (value instanceof Error) throw value;
          return value;
        }},
        onScene: (scene) => {{ last = scene; notice = ""; }},
        onFailure: () => {{ notice = OFFLINE_TEXT(); }},
        setIntervalFn: (fn, ms) => {{ callback = fn; interval = ms; return 7; }},
        clearIntervalFn: (id) => {{ if (id === 7) cleared += 1; }},
      }});
      await poller.start();
      await callback();
      const afterFailure = {{ calls, last: last.name, notice }};
      poller.stop();
      await callback();
      console.log(JSON.stringify({{
        interval, pollMs: POLL_MS, afterFailure, callsAfterStop: calls, cleared,
      }}));
    """)
    assert out == {
        "interval": 4000,
        "pollMs": 4000,
        "afterFailure": {
            "calls": 2,
            "last": "first",
            "notice": "Sin conexión; reintento en 4 s",
        },
        "callsAfterStop": 2,
        "cleared": 1,
    }


def test_routes(env):
    assert env.client.get("/gui/api/offices").status_code == 401
    assert env.client.get("/gui/api/offices", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert env.client.get("/gui/api/offices/demo").status_code == 401
    assert env.client.get("/gui/api/offices/demo", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert env.client.get("/gui/api/offices/demo/scene").status_code == 401
    assert env.client.get("/gui/api/offices/demo/scene", headers={"Authorization": "Bearer wrong"}).status_code == 401

    listing = get(env, "/offices")
    assert listing.status_code == 200
    assert listing.json() == {"offices": [{"id": "demo", "name": "Demo", "state": "ok", "areas": 2}],
                              "example_available": False}

    detail = get(env, "/offices/demo")
    assert detail.status_code == 200
    assert detail.json() == {**DETAIL, "requirements": REQUIREMENTS,
                            "source_update": {"tracked": False, "available": False, "changed": False}}
    scene = get(env, "/offices/demo/scene")
    assert scene.status_code == 200
    assert scene.json() == SCENE
    assert get(env, "/offices/missing").status_code == 404
    assert get(env, "/offices/missing/scene").status_code == 404


def test_no_offices_changes_nothing(tmp_path):
    settings = Settings(
        _env_file=None,
        local_dir=tmp_path / "local",
        worker_enabled=False,
        mock_mode=True,
        gemini_api_key="",
        openai_api_key="",
        openai_enabled=False,
        gui_token_file=tmp_path / "gui-token",
    )
    services = ApplicationServices.create(settings, dry_run=True)
    registry = services.offices._registry_path
    assert not registry.exists()
    token = ensure_token(settings.gui_token_file)
    try:
        with TestClient(create_app(services=services), base_url="http://127.0.0.1") as client:
            response = client.get("/gui/api/offices", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        assert response.json() == {"offices": [], "example_available": True}
        assert not registry.exists()
    finally:
        services.runs.close()


@needs_node
def test_simple_office_view_shows_each_area_level_in_plain_words_en_and_es():
    """GUI5-T25: in simple mode, #offices keeps each area's privacy level in plain words, with its help and actions, in EN and ES."""
    from tests.test_gui9_launch import DOM_PRELUDE

    office = {**OFFICE, "areas": [{"id": area} for area in ("one", "two", "three", "four")]}
    scene = {**SCENE, "areas": [
        {"id": "one", "name": "Area one", "state": "idle", "label": "", "data_class": "non_sensitive", "members": []},
        {"id": "two", "name": "Area two", "state": "idle", "label": "", "data_class": "sensitive", "members": []},
        {"id": "three", "name": "Area three", "state": "idle", "label": "", "data_class": "restricted", "members": []},
        {"id": "four", "name": "Area four", "state": "idle", "label": "", "data_class": None, "members": []},
    ]}
    script = DOM_PRELUDE + r"""
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      document.hidden = false;
      const { setLanguage } = await import(__I18N__);
      await import(__EXT_I18N__);
      const { setCurrentMode } = await import(__MODE__);
      const { OfficesView } = await import(__VIEW__);
      const { render, html } = await import(__PREACT__);
      const office = __OFFICE__;
      const scene = __SCENE__;
      const ok = (body) => ({ ok: true, status: 200, json: async () => body });
      globalThis.fetch = async (path) => {
        const url = String(path).split("?")[0];
        if (url === "/gui/api/offices") return ok({ offices: [office], example_available: false });
        if (url === "/gui/api/offices/demo") return ok({ ...office, version: "1", requirements: { areas: [] } });
        if (url === "/gui/api/offices/demo/scene") return ok(scene);
        throw new Error("Unexpected fetch: " + path);
      };
      setCurrentMode("simple");
      const results = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        const root = document.createElement("div");
        try {
          render(html`<${OfficesView} token="token" route=${null} />`, root);
          const areaRows = () => allElements(root).filter((node) => hasClass(node, "offices-area"));
          await waitUntil(() => areaRows().length === 4, 5000, "four area rows in " + lang);
          const officeActions = allElements(root).filter((node) => hasClass(node, "offices-office-actions"))
            .flatMap((node) => allElements(node))
            .filter((node) => node.localName === "button" && hasClass(node, "btn") && !node.disabled)
            .map((node) => node.textContent.trim());
          const areas = areaRows().map((row) => {
            const nodes = allElements(row);
            const meta = nodes.filter((node) => hasClass(node, "offices-meta")).map((node) => node.textContent.trim());
            const help = nodes.find((node) => node.localName === "button" && hasClass(node, "help-toggle")
              && (node.getAttribute("aria-controls") || "") === "help-offices-levels-more");
            const actions = nodes.filter((node) => ["a", "button"].includes(node.localName) && hasClass(node, "btn"))
              .map((node) => node.textContent.trim());
            return { meta, help: Boolean(help), actions, text: row.textContent };
          });
          // UX-T15: the rarer actions sit in «⋯»; open each menu and read its enabled entries.
          const menuItems = (scope) => allElements(allElements(scope).find((node) => hasClass(node, "offices-menu")))
            .filter((node) => node.getAttribute("role") === "menuitem" && !node.disabled).map((node) => node.textContent.trim());
          const openMenu = async (scope, label) => {
            const more = allElements(scope).find((node) => node.getAttribute("aria-haspopup") === "menu");
            more.emit("click");
            await waitUntil(() => allElements(scope).some((node) => hasClass(node, "offices-menu")), 5000, label + " in " + lang);
            const items = menuItems(scope);
            more.emit("click");
            await waitUntil(() => !allElements(scope).some((node) => hasClass(node, "offices-menu")), 5000, label + " closed in " + lang);
            return items;
          };
          const officeMenu = await openMenu(allElements(root).find((node) => hasClass(node, "offices-office-actions")), "the office menu");
          const areaMenus = [];
          for (const row of areaRows()) areaMenus.push(await openMenu(row, "an area menu"));
          results[lang] = { areas, officeActions, officeMenu, areaMenus };
        } finally {
          render(null, root);
        }
      }
      console.log(JSON.stringify(results));
    """
    for key, value in {
        "__I18N__": (JS / "i18n.js").as_uri(), "__EXT_I18N__": (EXT / "i18n.js").as_uri(),
        "__MODE__": (JS / "gui-mode.js").as_uri(), "__VIEW__": (EXT / "index.js").as_uri(),
        "__PREACT__": (STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri(),
    }.items():
        script = script.replace(key, json.dumps(value))
    script = script.replace("__OFFICE__", json.dumps(office)).replace("__SCENE__", json.dumps(scene))
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", timeout=60)
    assert completed.returncode == 0, completed.stderr
    out = json.loads(completed.stdout)
    levels = {"en": ["Level: Normal", "Level: Sensitive", "Level: Local only", "Level: No level set"],
              "es": ["Nivel: Normal", "Nivel: Sensible", "Nivel: Solo local", "Nivel: Sin nivel"]}
    actions = {"en": ["Ask this area", "Export area", "Remove"], "es": ["Pedir a esta área", "Exportar área", "Quitar"]}
    privacy = {"en": "Privacy", "es": "Privacidad"}
    for lang in ("en", "es"):
        # The office privacy button stays reachable and enabled in simple mode, inside «⋯» since UX-T15.
        assert privacy[lang] in out[lang]["officeMenu"], (lang, out[lang]["officeMenu"])
        assert out[lang]["officeActions"] == ["Add an area" if lang == "en" else "Añadir un área", "⋯"]
        rows = out[lang]["areas"]
        for row, level in zip(rows, levels[lang], strict=True):
            assert level in row["meta"], (lang, level, row["meta"])
        for row, menu in zip(rows, out[lang]["areaMenus"], strict=True):
            assert row["actions"] == [actions[lang][0], "⋯"], (lang, row)
            assert menu == actions[lang][1:], (lang, menu)  # «Export area» and «Remove» stay reachable and enabled
            assert row["help"], (lang, row)  # the levels help stays reachable next to each level
            for code in ("non_sensitive", "restricted", "data_class", "null", "undefined"):
                assert code not in row["text"], (lang, code, row["text"])
