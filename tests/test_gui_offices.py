# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""VOF-T01: the read-only Offices view, its scene model, and GUI routes."""
from __future__ import annotations

import functools
import http.server
import json
import re
import shutil
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from edge_gate import EDGE, EdgeServer, needs_edge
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
            ["orchestrator", "La oficina", "Sin trabajo ahora", "", ""],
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


# --- UX-T45: the list does not move while it loads -----------------------------------------------------------------------

@needs_node
def test_the_cards_are_drawn_together_and_the_last_list_stays_until_the_next_one_is_read():
    from tests.test_gui9_launch import DOM_PRELUDE

    script = DOM_PRELUDE + r"""
      document.addEventListener = () => {}; document.removeEventListener = () => {};
      // The waits of 3 s that are still running: leaving the page has to end them.
      const waits = new Set(), start = globalThis.setTimeout, stop = globalThis.clearTimeout;
      globalThis.setTimeout = (run, ms) => { const id = start(() => { waits.delete(id); run(); }, ms); if (ms === 3000) waits.add(id); return id; };
      globalThis.clearTimeout = (id) => { waits.delete(id); stop(id); };
      const { setLanguage, t } = await import(__I18N__);
      const { setCurrentMode } = await import(__MODE__);
      const { OfficesView } = await import(__VIEW__);
      const { render, html } = await import(__PREACT__);
      setLanguage("en"); setCurrentMode("simple");

      const ok = (body) => ({ ok: true, status: 200, json: async () => body });
      const failed = { ok: false, status: 500, json: async () => ({ detail: { message: "" } }) };
      const later = () => { let answer; const read = new Promise((resolve) => { answer = resolve; }); return { read, answer }; };
      const [one, two, three] = ["one", "two", "three"].map((id) => ({ id, name: "Office " + id, state: "ok" }));
      const sceneOf = (id, areas = 1) => ok({ office: { id, name: id, state: "ok" }, orchestrator: { state: "idle" },
        areas: Array.from({ length: areas }, (_, n) => ({ id: "a" + n, name: "Area " + n, state: "idle", members: [], degraded: [] })) });
      const plain = { list: () => ok({ offices: [one, two] }), detail: (id) => ok({ id, requirements: { areas: [] }, areas: [] }), scene: (id) => sceneOf(id) };
      let server = plain;
      const calls = [];
      globalThis.fetch = async (path, options = {}) => {
        const [, , , , id, kind] = String(path).split("/");
        calls.push([kind || (id ? "detail" : "list"), id || ""].join(" ").trim());
        if (options.method === "POST") return ok({ kept_data: true });
        return !id ? server.list() : kind === "scene" ? server.scene(id) : server.detail(id);
      };

      const find = (node, cls) => allElements(node).filter((n) => hasClass(n, cls));
      const root = document.createElement("div");
      const show = (token) => render(html`<${OfficesView} token=${token} route=${null} />`, root);
      const leave = () => render(null, root);
      const pause = () => new Promise((resolve) => start(resolve, 200));    // longer than the frame that Preact waits to run the effects
      const cards = () => find(root, "offices-card");
      const until = (label, ready) => waitUntil(ready, 6000, label);
      // What the person sees: the texts of the page, and for each card its name, the kind of its state, its areas, its errors and whether it has its button.
      const seen = () => ({
        loading: allElements(root).some((n) => n.getAttribute?.("role") === "status" && n.textContent === t("ext.offices.loading")),
        empty: find(root, "offices-empty").length > 0,
        error: allElements(root).some((n) => hasClass(n, "error") && !cards().some((card) => allElements(card).includes(n))),
        cards: cards().map((card) => [find(card, "offices-title")[0].textContent, find(card, "offices-office-state")[0].getAttribute("class").split(" is-")[1],
          find(card, "offices-area").length, find(card, "error").length, find(find(card, "offices-session-action")[0], "btn").length === 1]),
      });
      const out = {};

      // The first read of the first office is late: nothing is drawn until it arrives, and then both together.
      let wait = later();
      server = { ...plain, scene: (id) => (id === "one" ? wait.read : sceneOf(id)) };
      show("late"); await until("the reads", () => calls.includes("scene two")); await pause();
      out.lateBefore = seen(); out.waitsWhileReading = waits.size;
      wait.answer(sceneOf("one", 2)); await until("late", () => cards().length > 0);
      out.lateAfter = seen();
      leave();

      // Reads that fail leave their card in its place, with its notice and its button.
      server = { ...plain, scene: (id) => (id === "one" ? failed : sceneOf(id)), detail: (id) => (id === "two" ? failed : plain.detail(id)) };
      show("failed"); await until("failed", () => cards().length > 0);
      out.failed = seen();
      leave();

      // More than 3 s: the cards are drawn without that read, which goes on and changes only its own card.
      wait = later(); calls.length = 0;
      server = { ...plain, scene: (id) => (id === "one" ? wait.read : sceneOf(id)) };
      const from = Date.now();
      show("slow"); await until("slow", () => cards().length > 0);
      out.slowMs = Date.now() - from; out.slowBefore = seen();
      wait.answer(sceneOf("one", 2)); await until("the slow read", () => find(cards()[0], "offices-area").length === 2);
      out.slowAfter = seen(); out.slowReads = calls.filter((call) => call === "scene one").length;
      leave();

      // Removing an office reads the list again: the one before stays until then.
      server = plain;
      show("keep"); await until("keep", () => cards().length > 0);
      wait = later(); server = { ...plain, list: () => wait.read };
      const press = (node, text) => allElements(node).find((n) => n.localName === "button" && n.textContent.trim() === text).emit("click");
      find(find(cards()[0], "offices-office-actions")[0], "offices-more")[0].emit("click");
      await until("the menu", () => find(cards()[0], "offices-menu").length > 0); press(find(cards()[0], "offices-menu")[0], "Remove");
      await until("the question", () => find(cards()[0], "offices-remove-confirm").length > 0);
      calls.length = 0; press(find(cards()[0], "offices-remove-confirm")[0], "Remove");
      await until("the list again", () => calls.includes("list")); await pause();
      out.removing = seen();
      wait.answer(ok({ offices: [two] })); await until("without the first", () => cards().length === 1);
      out.removed = seen();
      leave();

      // Coming back: the last list at once, and the new one when it is read. Another token never sees it.
      wait = later(); show("keep"); out.back = seen(); await pause(); out.backWaiting = seen();
      wait.answer(ok({ offices: [two, three] })); await until("the new list", () => cards().length === 2);
      out.backAfter = seen();
      wait = later(); show("other"); await pause(); out.otherToken = seen();
      leave();

      // Coming back when the server does not answer: the error, and the cards say that they are not answering either.
      server = { list: () => failed, detail: () => failed, scene: () => failed };
      show("keep"); await until("offline", () => cards()[0]?.textContent.includes(t("ext.offices.offline")));
      out.backFailed = seen();
      leave();

      // The very first read fails; and «no offices» is not a list to keep: an office may have been installed meanwhile.
      show("new"); await until("the error", () => seen().error);
      out.firstFailed = seen();
      leave();
      server = { ...plain, list: () => ok({ offices: [] }) };
      show("none"); await until("empty", () => seen().empty);
      out.none = seen();
      leave();
      wait = later(); server = { ...plain, list: () => wait.read };
      show("none"); await pause(); out.noneBack = seen();
      leave();

      // Leaving in the middle of the first reads ends the wait.
      server = { ...plain, scene: () => later().read }; calls.length = 0;
      show("gone"); await until("the reads", () => calls.includes("scene two")); leave();
      out.waitsAfterLeaving = waits.size;
      console.log(JSON.stringify(out));
    """
    for key, path in {"__I18N__": JS / "i18n.js", "__MODE__": JS / "gui-mode.js", "__VIEW__": EXT / "index.js",
                      "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js"}.items():
        script = script.replace(key, json.dumps(path.as_uri()))
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", timeout=60)
    assert completed.returncode == 0, completed.stderr
    out = json.loads(completed.stdout)

    def page(*cards, loading=False, empty=False, error=False):
        return {"loading": loading, "empty": empty, "error": error,
                "cards": [[f"Office {name}", state, areas, errors, True] for name, state, areas, errors in cards]}

    ready, offline, reading = "ready", "offline", "loading"    # the kinds of officeStatus
    both = page(("one", ready, 1, 0), ("two", ready, 1, 0))
    assert out["lateBefore"] == page(loading=True) and out["waitsWhileReading"] == 1
    assert out["lateAfter"] == page(("one", ready, 2, 0), ("two", ready, 1, 0))
    assert out["failed"] == page(("one", offline, 0, 0), ("two", ready, 1, 1))
    assert out["slowMs"] >= 2900
    assert out["slowBefore"] == page(("one", reading, 0, 0), ("two", ready, 1, 0))
    assert out["slowAfter"] == page(("one", ready, 2, 0), ("two", ready, 1, 0)) and out["slowReads"] == 1
    assert out["removing"] == both and out["removed"] == page(("two", ready, 1, 0))
    assert out["back"] == out["backWaiting"] == page(("two", ready, 1, 0))
    assert out["otherToken"] == page(loading=True)
    assert out["backAfter"] == page(("two", ready, 1, 0), ("three", ready, 1, 0))
    assert out["backFailed"] == page(("two", offline, 0, 1), ("three", offline, 0, 1), error=True)
    assert out["firstFailed"] == page(error=True)
    assert out["none"] == page(empty=True) and out["noneBack"] == page(loading=True)
    assert out["waitsAfterLeaving"] == 0


EDGE_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>uxt45</title>
<link rel="icon" href="data:,"><link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/extensions/offices/style.css"><div id="root"></div>
<script type="module">
  import { setCurrentMode } from "/js/gui-mode.js";
  import { setLanguage, t } from "/js/i18n.js";
  import { OfficesView } from "/extensions/offices/index.js";
  import { render, html } from "/vendor/htm-preact-standalone.module.js";
  const root = document.getElementById("root"), pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const ok = (body) => ({ ok: true, status: 200, json: async () => body });
  const offices = [{ id: "one", name: "One", state: "ok" }, { id: "two", name: "Two", state: "ok" }];
  const missing = [{ code: "team_not_approved", fix: { label: "Approve", href: "#new/team/v1", action: null } }];
  const sceneOf = (id, areas, degraded) => ok({ office: { id, state: "ok" }, orchestrator: { state: "idle" },
    areas: areas.map((name) => ({ id: name, name, state: "idle", data_class: "non_sensitive", members: [], degraded })) });
  setCurrentMode("simple"); setLanguage("es");
  // Draws the list with the first read of the first office late, failed or slow, and gives each different picture that was
  // painted from the moment the second button is there: its place, and the state, the areas and the height of both cards.
  window.show = async (first) => {
    render(null, root);
    window.fetch = async (path) => {
      const [, , , , id, kind] = String(path).split("/");
      if (!id) return ok({ offices });
      if (kind !== "scene") return ok({ id, requirements: { areas: [] }, areas: [] });
      if (id === "two") return sceneOf(id, ["Menu"], []);
      await pause({ late: 500, failed: 200, slow: 4500 }[first]);
      return first === "failed" ? { ok: false, status: 500, json: async () => ({}) } : sceneOf(id, ["Menu", "Shop"], missing);
    };
    const pictures = [], started = performance.now();
    let loading = false, drawnAt = 0, last = "", sampling = true;
    const sample = () => {
      if (!sampling) return;
      requestAnimationFrame(sample);
      const cards = [...root.querySelectorAll(".offices-card")], button = cards[1]?.querySelector(".offices-session-action .btn");
      if (!cards.length) { loading ||= root.textContent.includes(t("ext.offices.loading")); return; }
      drawnAt ||= performance.now() - started;
      const place = button?.getBoundingClientRect();
      const picture = { cards: cards.length, top: Math.round(place?.top), left: Math.round(place?.left),
        states: cards.map((card) => card.querySelector(".offices-office-state").className.split(" is-")[1]), areas: cards.map((card) => card.querySelectorAll(".offices-area").length),
        heights: cards.map((card) => Math.round(card.getBoundingClientRect().height)) };
      if (JSON.stringify(picture) !== last) { last = JSON.stringify(picture); pictures.push(picture); }
    };
    requestAnimationFrame(sample);
    render(html`<${OfficesView} token=${first + innerWidth} route=${null} />`, root);
    const end = performance.now() + 8000;
    while (performance.now() < end && !(first === "failed" ? pictures.length : pictures.at(-1)?.areas[0] === 2)) await pause(25);
    await pause(400);
    sampling = false;
    return { loading, drawnAt, pictures };
  };
</script>"""


@needs_node
@needs_edge
def test_in_edge_the_second_button_stays_in_its_place_while_the_first_office_loads(tmp_path):
    from tests.test_ofa_t11 import EDGE_RUN

    walk = EDGE_RUN.split("  const measure = `")[0] + r"""
  const cases = [];
  for (const width of [390, 1280]) {
    await send("Emulation.setDeviceMetricsOverride", { width, height: 844, deviceScaleFactor: 1, mobile: width < 600 });
    for (const first of ["late", "failed", "slow"]) cases.push({ width, first, ...await evaluate(`window.show(${JSON.stringify(first)})`) });
  }
  console.log(JSON.stringify({ problems, cases }));
} finally { ws?.close(); await closeEdge(browser, port); }
"""

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path != "/uxt45.html":
                return super().do_GET()
            body = EDGE_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = EdgeServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(STATIC_DIR)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        done = subprocess.run([NODE, "--input-type=module", "-e", walk, f"http://127.0.0.1:{server.server_address[1]}/uxt45.html",
                               str(EDGE), str(tmp_path / "edge-profile")], capture_output=True, text=True, encoding="utf-8", timeout=120)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["problems"] == [] and len(out["cases"]) == 6
    for case in out["cases"]:
        pictures = case["pictures"]
        assert case["loading"] is True and pictures[0]["cards"] == 2, case
        if case["first"] != "slow":    # one picture from the first moment: nothing moved
            state, areas = ("approve", 2) if case["first"] == "late" else ("offline", 0)
            assert len(pictures) == 1 and pictures[0]["areas"] == [areas, 1] and pictures[0]["states"] == [state, "ready"], case
            continue
        before, after = pictures    # two: the slow card grows once, when its read arrives, and only that one
        assert case["drawnAt"] >= 2900 and before["states"] == ["loading", "ready"] and before["areas"] == [0, 1], case
        assert after["areas"] == [2, 1] and after["heights"][0] > before["heights"][0] and after["heights"][1] == before["heights"][1], case
        assert after["top"] - before["top"] == after["heights"][0] - before["heights"][0] and after["left"] == before["left"], case
