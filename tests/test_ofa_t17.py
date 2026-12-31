# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T17: an office looks and works like a chat. Its areas are buttons with their own names, the box stays at the bottom,
what the person wrote is the request, and the coordinator says in one sentence who takes it."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from edge_gate import needs_edge
from multiagent.api import create_app
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from multiagent.services.office_draft import OfficeDraftServices
from test_office_install_card import _install
from test_offices_install import make_settings
from tests.test_gui9_launch import DOM_PRELUDE

ROOT = Path(__file__).resolve().parents[1]
JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
OFFICE = "equipo-web-bilingue"
AREAS = ["Redacción clara", "Revisión bilingüe", "Revisión web", "Desarrollo web"]
PURPOSES = ["Simplificar un texto.", "Comparar idiomas.", "Revisar una página.", "Corregir un error."]
HIDDEN_WORDS = ("workflow", "draft", "mock", "json", "contract", "prompt")

# The page of «New session» on a fake DOM. `SERVE` answers its requests: from a real server, or from the payloads of a test.
SCENE = "const nativeFetch = globalThis.fetch.bind(globalThis);\n" + DOM_PRELUDE + r"""
  FakeNode.prototype.focus = function () { if (!this.disabled) document.activeElement = this; };
  const { setCurrentMode } = await import(__MODE_JS__);
  const { setLanguage, t } = await import(__I18N_JS__);
  const { render, html } = await import(__PREACT_JS__);
  const { NewSession } = await import(__NEW_SESSION_JS__);
  const calls = [];
  const reply = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
  const pause = (ms = 40) => new Promise((resolve) => setTimeout(resolve, ms));
  let answer;
  globalThis.fetch = async (path, options = {}) => {
    const call = { method: options.method || "GET", path: String(path), body: options.body ? JSON.parse(options.body) : null };
    calls.push(call);
    return answer(call, options);
  };
  let root = document.createElement("div");
  const byClass = (name, scope = root) => allElements(scope).find((node) => hasClass(node, name));
  const allByClass = (name, scope = root) => allElements(scope).filter((node) => hasClass(node, name));
  const byId = (id) => allElements(root).find((node) => node.id === id);
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const named = (text) => allElements(root).find((node) => node.localName === "button" && node.textContent.trim() === text);
  const box = () => byId("ns-composer-input");
  const areas = () => allByClass("ns-area");
  const area = (name) => areas().find((node) => byClass("ns-area-name", node).textContent === name);
  const tag = () => byClass("ns-area-tag");
  const tagName = () => words(byClass("ns-area-tag-name"));
  const type = (text) => { const field = box(); field.value = text; field.emit("input", { target: field, currentTarget: field }); };
  const send = async (text) => {
    type(text);
    await waitUntil(() => !byClass("ns-send").disabled && box().value === text, 5000, "the box is ready");
    byClass("ns-composer").emit("submit", { target: byClass("ns-composer") });
  };
  const summary = () => byClass("ns-confirm");
  const ready = () => waitUntil(() => Boolean(summary()) && !byClass("ns-send").disabled && posts("/gui/api/runs/preview").length > 0, 8000, "the summary: " + said().join(" | "));
  const words = (node) => (node.nodeType === 3 ? node.data : hasClass(node, "sr-only") || node.hidden || node.getAttribute("hidden") !== null ? "" : node.childNodes.map(words).join(""));
  const said = () => allByClass("ns-msg", byClass("ns-thread")).map((node) => (hasClass(node, "ns-user") ? "> " : "") + words(node));
  const answers = () => allByClass("ns-answer").map((node) => node.childNodes.filter((item) => item.nodeType === 1).map(words));
  const posts = (path) => calls.filter((call) => call.method === "POST" && call.path === path);
  const places = () => { const nodes = allElements(root);
    return { log: nodes.findIndex((node) => hasClass(node, "ns-thread")), box: nodes.findIndex((node) => hasClass(node, "ns-composer")),
      summary: nodes.findIndex((node) => hasClass(node, "ns-confirm")), areas: nodes.findIndex((node) => hasClass(node, "ns-area")) }; };
  const mount = (hash, { lang = "es", mode = "simple", mock = true } = {}) => {
    render(null, root);
    setLanguage(lang);
    setCurrentMode(mode);
    location._hash = hash;
    root = document.createElement("div");
    render(html`<${NewSession} token="fake" mock=${mock} />`, root);
  };
"""

FAKE = r"""
  const office = __OFFICE__;
  answer = ({ method, path, body }) => {
    const list = office.inputs;
    if (path === "/gui/api/offices") return reply({ offices: [{ id: office.id, name: office.name }] });
    if (path === "/gui/api/offices/" + office.id) return reply({ id: office.id, name: office.name, areas: office.areas });
    if (path.endsWith("/scene")) return reply({ office: { id: office.id }, areas: office.areas.map(() => ({ data_class: "non_sensitive" })) });
    if (path.endsWith("/privacy")) return reply({ areas: office.areas.map((item) => ({ id: item.id, data_class: "non_sensitive", cloud_effective: true })) });
    const flow = /^\/gui\/api\/workflows\/([^/]+)\/inputs\?bundle=(.+)$/.exec(path);
    if (flow) return reply(list[decodeURIComponent(flow[2]).split("__")[1] + "/" + flow[1]]);
    const listed = /^\/gui\/api\/workflows\?bundle=(.+)$/.exec(path);
    if (listed) { const id = decodeURIComponent(listed[1]);
      return reply(Object.keys(list).filter((key) => id.endsWith("__" + key.split("/")[0])).map((key) => ({ id: key.split("/")[1], bundle: id }))); }
    if (path === "/gui/api/new-session/interpret") return reply(office.interpret || { source: "keywords", reason: "no_match", proposal: null });
    if (path === "/gui/api/connections") return reply({ connections: office.connections || [] });
    if (path === "/gui/api/composer/executors") return reply({ executors: office.executors || [] });
    if (path === "/gui/api/runs/preview") return office.preview_error ? reply({ detail: { code: "invalid_state", message: "x", details: {} } }, 409)
      : reply({ routing: { steps: [] }, steps: [], missing_inputs: [], empty_optional_inputs: [] });
    if (path === "/gui/api/runs" && method === "POST") return reply({ id: "run-1" });
    if (path === "/gui/api/bundles") return reply([]);
    if (path.startsWith("/gui/api/project-folders")) return reply({ folders: office.folders || [] });
    if (path.startsWith("/gui/api/composer/options")) return reply({ options: office.options || [] });
    if (path.startsWith("/gui/api/sessions")) return reply({ sessions: [] });
    if (path.startsWith("/gui/api/executors/launches")) return reply({ launches: [] });
    return reply([]);
  };
"""

REAL = r"""
  answer = ({ path }, options) => nativeFetch(__BASE__ + path, { ...options, headers: { ...options.headers, Authorization: "Bearer " + __TOKEN__ } });
"""


def run_page(body: str, **values) -> dict:
    values |= {"MODE_JS": (JS / "gui-mode.js").as_uri(), "I18N_JS": (JS / "i18n.js").as_uri(),
               "PREACT_JS": (STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri(),
               "NEW_SESSION_JS": (JS / "new-session.js").as_uri()}
    for name, value in values.items():
        body = body.replace(f"__{name}__", json.dumps(value))
    done = subprocess.run([NODE, "--input-type=module", "-"], input=body, capture_output=True, text=True, encoding="utf-8", timeout=90)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def node(body: str) -> dict:
    """Runs a script with the two pure models: `m` (New session) and `o` (the chat of an office)."""
    head = "".join(f"const {name} = await import({json.dumps((JS / file).as_uri())});\n"
                   for name, file in (("m", "new-session-model.js"), ("o", "office-chat-model.js"), ("i", "i18n.js")))
    done = subprocess.run([NODE, "--input-type=module", "-"], input=head + body, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def flow(description: str, *inputs: dict) -> dict:
    return {"description": description, "steps": [], "inputs": list(inputs or [REQUEST])}


REQUEST = {"name": "request", "label": "Encargo", "type": "long_text", "required": True}
BAKERY = {
    "id": "bakery", "name": "Panadería Luz",
    "areas": [{"id": "menu", "name": "Menú"}, {"id": "orders", "name": "Pedidos"}],
    "inputs": {"menu/draft": flow("Escribe los platos de la semana."), "orders/draft": flow("Ordena las entregas a clientes.")},
}


def page(steps: str, office: dict = BAKERY) -> dict:
    return run_page(SCENE + FAKE + steps + "\n  render(null, root);\n", OFFICE=office)


class RealOffice:
    """The GUI server in test mode with an office of four areas, installed from a draft as a person does it."""

    def __init__(self, folder: Path):
        self.services = ApplicationServices.create(make_settings(folder / "local"), dry_run=True,
                                                   bundles={"general": ROOT / "examples" / "bundles" / "general"})
        draft = {"name": "Equipo web bilingüe", "description": "Prepara y revisa textos para un sitio.", "areas": [
            {"name": name, "purpose": purpose, "asks": "Qué necesitas.", "delivers": "Un texto.", "rules": ["Frases cortas."],
             "sensitive": False} for name, purpose in zip(AREAS, PURPOSES)]}
        package = OfficeDraftServices(self.services).package_bytes(draft, language="es")
        _install(self.services, self.services.offices.stage_zip(package, filename="equipo.zip"))
        self.token = ensure_token(self.services.settings.gui_token_file)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.server = uvicorn.Server(uvicorn.Config(create_app(services=self.services), host="127.0.0.1", port=self.port, log_level="warning", timeout_graceful_shutdown=3))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        end = time.monotonic() + 30
        while not self.server.started and time.monotonic() < end:
            time.sleep(0.02)
        assert self.server.started

    def page(self, steps: str) -> dict:
        return run_page(SCENE + REAL + steps + "\n  render(null, root);\n", BASE=self.base, TOKEN=self.token)

    def close(self):
        self.server.should_exit = True
        self.thread.join(20)
        self.services.bundle_scans.close()
        self.services.runs.close()


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    office = RealOffice(tmp_path_factory.mktemp("office"))
    yield office
    office.close()


# --- criterion 1: the areas, with their own names ------------------------------------------------------------------

@needs_node
def test_a_drafted_office_shows_its_name_and_four_areas_by_name(real):
    out = real.page(f"""
      mount("#new/office/{OFFICE}");
      await waitUntil(() => areas().length === 4 && !areas()[0].disabled, 8000, "the areas");
      await waitUntil(() => allByClass("ns-area-what").length === 4, 8000, "what each one does");
      const text = words(root);
      console.log(JSON.stringify({{ title: allElements(root).filter((node) => node.localName === "h1").map(words), test: byClass("ns-office-test")?.textContent,
        about: byClass("ns-office-test")?.getAttribute("title"), true_about: t("shell.mock_title"),
        names: allByClass("ns-area-name").map(words), what: allByClass("ns-area-what").map(words), text,
        hint: byClass("ns-need-title")?.textContent, described: areas().every((node) => Boolean(node.getAttribute("aria-describedby"))),
        folder: Boolean(byClass("ns-folder-bar")), starters: allByClass("ns-suggestion").length }}));
    """)
    assert out["title"] == ["Equipo web bilingüe"] and out["test"] == "Modo de prueba" and out["hint"] == "¿Qué necesitas?"
    assert out["about"] == out["true_about"] and "de verdad" in out["about"]        # apps work for real and use their quota
    assert sorted(out["names"]) == sorted(AREAS) and sorted(out["what"]) == sorted(PURPOSES)
    assert out["described"] is True and out["folder"] is False and out["starters"] == 0
    assert not [word for word in HIDDEN_WORDS if word in out["text"].lower()]


@needs_node
def test_an_office_that_is_not_in_test_mode_does_not_say_so():
    out = page("""
      mount("#new/office/bakery", { mock: false, lang: "en" });
      await waitUntil(() => areas().length === 2, 5000, "the areas");
      console.log(JSON.stringify({ test: Boolean(byClass("ns-office-test")), title: byClass("ns-need-title").textContent }));
    """)
    assert out == {"test": False, "title": "What do you need?"}


@needs_node
def test_two_flows_in_one_area_show_the_area_and_the_flow_and_each_opens_its_own():
    office = {**BAKERY, "inputs": {**BAKERY["inputs"], "menu/price_list": flow("Prepara la lista de precios."),
                                   "menu/weekly_menu": flow("Escribe los platos de la semana.")}}
    del office["inputs"]["menu/draft"]
    out = page("""
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 3, 5000, "the areas");
      const shown = areas().map((node) => [byClass("ns-area-name", node).textContent, byClass("ns-area-flow", node)?.textContent || ""]);
      click(areas().find((node) => byClass("ns-area-flow", node)?.textContent === "Price list"));
      await waitUntil(() => Boolean(tag()), 5000, "the tag");
      const chosen = tagName();
      await send("Los precios de mayo");
      await ready();
      const body = posts("/gui/api/runs/preview").at(-1).body;
      console.log(JSON.stringify({ shown, chosen, body, title: byClass("ns-confirm-title").textContent }));
    """, office)
    assert sorted(out["shown"]) == [["Menú", "Price list"], ["Menú", "Weekly menu"], ["Pedidos", ""]]
    assert "Menú" in out["chosen"] and "Price list" in out["chosen"]
    assert out["body"]["workflow_id"] == "price_list" and out["body"]["bundle"] == "bakery__menu"
    assert "Menú" in out["title"] and "Price list" in out["title"]


# --- criterion 2: written once ---------------------------------------------------------------------------------------

@needs_node
def test_writing_and_sending_once_reaches_the_summary_on_a_real_server(real):
    out = real.page(f"""
      mount("#new/office/{OFFICE}");
      await waitUntil(() => allByClass("ns-area-what").length === 4, 8000, "the areas");
      await send("Simplificar un texto para dueños de casas");
      await ready();
      await waitUntil(() => summary().getAttribute("aria-busy") !== "true" && Boolean(named("Empezar")) && !named("Empezar").disabled, 8000, "it can be launched");
      console.log(JSON.stringify({{ said: said(), speaker: allByClass("ns-speaker").map(words), summary: words(summary()),
        title: byClass("ns-confirm-title").textContent, box: box().value, asked: Boolean(byClass("ns-question")),
        preview: posts("/gui/api/runs/preview").at(-1).body, runs: posts("/gui/api/runs").length }}));
    """)
    text = "Simplificar un texto para dueños de casas"
    assert out["said"][0] == "> " + text and out["asked"] is False and out["box"] == ""
    assert out["said"][1] == "Se lo paso a Redacción clara, porque se encarga de esto: Simplificar un texto."
    assert out["said"][2:] == ["Listo para iniciar: Redacción clara."] and out["speaker"] == ["Coordinación"]
    assert out["preview"]["inputs"] == {"request": text} and out["preview"]["bundle"] == f"{OFFICE}__redaccion-clara"
    assert "Verás un texto de ejemplo, no una respuesta real." in out["summary"] and "Encargo" not in out["summary"]      # OFA-T19: the request is above, said once
    assert "Redacción clara" in out["title"] and "draft" not in out["title"].lower()
    assert out["runs"] == 0                                    # nothing runs until the person launches


@needs_node
def test_only_what_is_required_and_missing_is_asked():
    office = {**BAKERY, "inputs": {**BAKERY["inputs"], "menu/draft": flow(
        "Escribe los platos de la semana.",
        {"name": "tone", "label": "Tono", "type": "text", "required": False}, REQUEST,
        {"name": "size", "label": "Tamaño", "type": "choice", "choices": ["corto", "largo"], "required": True})}}
    out = page("""
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      click(area("Menú"));
      await send("Sopa y pan");
      await waitUntil(() => Boolean(byClass("ns-question")), 5000, "the one question");
      const asked = byClass("ns-q-label").textContent;
      click(named("corto"));
      await ready();
      console.log(JSON.stringify({ asked, said: said(), body: posts("/gui/api/runs/preview").at(-1).body }));
    """, office)
    assert out["asked"] == "Tamaño" and out["body"]["inputs"] == {"tone": "", "request": "Sopa y pan", "size": "corto"}
    assert out["said"].count("> Sopa y pan") == 1 and out["said"][-1] == "Listo para iniciar: Menú."


@needs_node
def test_the_launch_sends_the_office_as_project_and_no_folder():
    # The folder of a single session stays chosen for «New session», but it is not shown in an office, so it is not sent either.
    office = {**BAKERY, "folders": [{"id": "f1", "name": "site", "path": "D:/site", "available": True, "permission": "write", "warnings": []}]}
    out = page("""
      storage.getItem = (key) => (key.includes("folder") ? "f1" : null);
      window.localStorage.getItem = storage.getItem;
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      await pause(120);
      click(area("Pedidos"));
      await send("Las entregas del lunes");
      await ready();
      await waitUntil(() => !named("Empezar").disabled, 5000, "the launch button");
      const visible = root.textContent;
      windowListeners.get("hashchange")?.clear();
      click(named("Empezar"));
      await waitUntil(() => posts("/gui/api/runs").length === 1, 5000, "the run");
      console.log(JSON.stringify({ body: posts("/gui/api/runs")[0].body, site: visible.includes("site") }));
    """, office)
    assert out["body"]["project_name"] == "Panadería Luz" and "project_folder_id" not in out["body"] and "folder_id" not in out["body"]
    assert out["site"] is False


# --- choosing an area, and who takes the request ----------------------------------------------------------------------

@needs_node
def test_touching_an_area_only_chooses_it_and_keeps_what_was_written():
    out = page("""
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      type("El menú del lunes");
      await pause();
      const before = calls.length;
      click(area("Pedidos"));
      await waitUntil(() => Boolean(tag()), 5000, "the tag");
      const chosen = { box: box().value, tag: tagName(), pressed: areas().map((node) => node.getAttribute("aria-pressed")), said: said().length,
        calls: calls.length - before, focus: document.activeElement === box(), inBox: allElements(byClass("ns-composer")).includes(tag()),
        described: (box().getAttribute("aria-describedby") || "").split(" ").includes(tag().id) };
      click(allElements(tag()).find((node) => node.localName === "button"));
      await waitUntil(() => !tag(), 5000, "the tag is gone");
      const cleared = { box: box().value, focus: document.activeElement === box() };
      click(area("Pedidos"));
      await waitUntil(() => Boolean(tag()), 5000, "the tag again");
      await send("El menú del lunes");
      await ready();
      console.log(JSON.stringify({ chosen, cleared, said: said(), asked: posts("/gui/api/new-session/interpret").length,
        body: posts("/gui/api/runs/preview").at(-1).body, tag: tagName() }));
    """)
    assert out["chosen"] == {"box": "El menú del lunes", "tag": "Pedidos", "pressed": ["false", "true"], "said": 0, "calls": 0,
                             "focus": True, "inBox": True, "described": True}
    assert out["cleared"] == {"box": "El menú del lunes", "focus": True}
    assert out["asked"] == 0 and out["body"]["bundle"] == "bakery__orders"      # the person chose: nobody guesses
    assert out["said"][1] == "Se lo paso a Pedidos, el área que elegiste." and out["tag"] == "Pedidos"


@needs_node
@pytest.mark.parametrize("lang, line", [("es", "Se lo paso a Pedidos, porque se encarga de esto: Ordena las entregas a clientes."),
                                        ("en", "I'm passing it to Pedidos, because it takes care of this: Ordena las entregas a clientes.")])
def test_a_clear_match_goes_to_its_area_in_one_sentence(lang, line):
    out = page(f"""
      mount("#new/office/bakery", {{ lang: "{lang}" }});
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      await send("Ordena las entregas del martes");
      await ready();
      console.log(JSON.stringify({{ said: said(), text: byClass("ns-thread").textContent }}));
    """)
    assert out["said"][1] == line
    assert not [word for word in (*HIDDEN_WORDS, "compar", "reason") if word in out["text"].lower()]


@needs_node
@pytest.mark.parametrize("reason", ["no_match", "office_not_normal", "disabled", "model_error"])
def test_when_it_is_not_clear_it_asks_who_prepares_it_and_one_tap_goes_on(reason):
    out = page("""
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      await send("Hola, buenos días");
      await waitUntil(() => said().length === 2 && !areas()[0].disabled, 5000, "the question");
      const asked = { said: said(), box: box().value, names: allByClass("ns-area-name").map(words), text: words(root), summary: Boolean(summary()) };
      click(area("Menú"));
      await ready();
      console.log(JSON.stringify({ asked, said: said(), body: posts("/gui/api/runs/preview").at(-1).body }));
    """, {**BAKERY, "interpret": {"source": "keywords", "reason": reason, "proposal": None}})
    assert out["asked"]["said"] == ["> Hola, buenos días", "¿Quién lo prepara?"] and out["asked"]["summary"] is False
    assert out["asked"]["names"] == ["Menú", "Pedidos"] and out["asked"]["box"] == ""
    assert not [word for word in (*HIDDEN_WORDS, "compar") if word in out["asked"]["text"].lower()]
    assert out["body"]["inputs"] == {"request": "Hola, buenos días"} and out["body"]["bundle"] == "bakery__menu"
    assert out["said"][2:] == ["> Menú", "Se lo paso a Menú, el área que elegiste.", "Listo para iniciar: Menú."]


@needs_node
def test_the_area_can_also_be_named_in_the_box():
    out = page("""
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      await send("Hola, buenos días");
      await waitUntil(() => said().length === 2, 5000, "the question");
      await send("pedidos");
      await ready();
      console.log(JSON.stringify({ body: posts("/gui/api/runs/preview").at(-1).body }));
    """)
    assert out["body"]["inputs"] == {"request": "Hola, buenos días"} and out["body"]["bundle"] == "bakery__orders"


@needs_node
def test_the_choice_of_the_local_model_wins_and_its_own_words_are_not_shown():
    office = {**BAKERY, "interpret": {"source": "model", "reason": "", "proposal": {
        "workflow_id": "draft", "bundle": "bakery__menu", "inputs": {"request": "otra cosa"}, "project_name": "Otro",
        "explanation": "Workflow draft shares 1 word."}}}
    out = kit("""
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      await send("Ordena las entregas del martes");
      await ready();
      console.log(JSON.stringify({ said: said(), body: posts("/gui/api/runs/preview").at(-1).body, project: (await launched()).project_name }));
    """, office)
    assert out["body"]["bundle"] == "bakery__menu" and out["body"]["inputs"] == {"request": "Ordena las entregas del martes"}
    assert out["said"][1] == "Se lo paso a Menú, porque se encarga de esto: Escribe los platos de la semana."
    assert out["project"] == "Panadería Luz"


@needs_node
def test_an_area_that_cannot_be_read_keeps_the_text_and_names_the_area():
    out = page("""
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      const before = answer;
      answer = (call, options) => (call.path.includes("/inputs") ? reply({ detail: { code: "x", message: "x", details: {} } }, 500) : before(call, options));
      click(area("Menú"));
      await send("Sopa y pan");
      await waitUntil(() => said().length === 1, 5000, "the message");
      console.log(JSON.stringify({ said: said(), box: box().value, disabled: box().disabled }));
    """)
    assert "Menú" in out["said"][0] and "draft" not in out["said"][0] and out["box"] == "Sopa y pan" and out["disabled"] is False


# --- criterion 3 and 5: the order, the keyboard and what is said -----------------------------------------------------------

@needs_node
def test_the_box_is_last_in_every_phase_and_takes_the_focus_after_sending():
    out = page("""
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      const seen = [places()];
      const log = byClass("ns-thread");
      const live = [log.getAttribute("role"), Boolean(log.getAttribute("aria-label"))];
      const last = () => { const top = byClass("ns"); return hasClass(top.childNodes.filter((node) => node.nodeType === 1).at(-1), "ns-composer-shell"); };
      const lasts = [last()];
      await send("Hola, buenos días");
      await waitUntil(() => said().length === 2 && document.activeElement === box(), 5000, "the focus after the question");
      seen.push(places()); lasts.push(last());
      click(area("Menú"));
      await ready();
      await waitUntil(() => document.activeElement === box() && !box().disabled, 5000, "the focus after the summary");
      seen.push(places()); lasts.push(last());
      const kept = byClass("ns-thread") === log;
      await send("Mejor la lista del martes");
      await waitUntil(() => posts("/gui/api/runs/preview").at(-1).body.inputs.request.endsWith("Mejor la lista del martes"), 5000, "the correction");
      await ready();
      await waitUntil(() => document.activeElement === box() && !box().disabled, 5000, "the focus again");
      seen.push(places()); lasts.push(last());
      console.log(JSON.stringify({ seen, lasts, live, kept, hidden: byClass("ns-composer-shell").hidden }));
    """)
    assert out["live"] == ["log", True] and out["kept"] is True and out["hidden"] is False
    assert out["lasts"] == [True, True, True, True]
    for places in out["seen"]:
        assert 0 <= places["log"] < places["box"] and places["areas"] < places["box"] and places["summary"] < places["box"]


@needs_node
def test_a_correction_asks_again_to_confirm_a_real_run():
    # OFA-T19: without a model that can do it there is nothing to confirm, so here the one of this computer is ready.
    office = {**BAKERY, "options": [{"id": "ollama", "kind": "local", "enabled": True, "available": True, "selectable": True}]}
    out = page("""
      mount("#new/office/bakery", { mock: false });
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      click(area("Menú"));
      await send("Sopa y pan");
      await ready();
      const checks = () => allElements(summary()).filter((node) => node.localName === "input" && node.type === "checkbox");
      const confirm = checks().at(-1);
      confirm.checked = true;
      confirm.emit("change", { target: confirm, currentTarget: confirm });
      await waitUntil(() => !named("Empezar").disabled, 5000, "confirmed");
      await send("Mejor arroz");
      await waitUntil(() => posts("/gui/api/runs/preview").at(-1).body.inputs.request === "Sopa y pan\\nMejor arroz", 5000, "the correction");
      await pause(150);
      console.log(JSON.stringify({ checked: checks().at(-1).checked, disabled: named("Empezar").disabled, runs: posts("/gui/api/runs").length }));
    """, office)
    assert out == {"checked": False, "disabled": True, "runs": 0}


@needs_node
def test_plus_keeps_the_rest_and_nothing_is_above_the_box():
    out = page("""
      const menu = async () => { click(byClass("ns-plus")); await waitUntil(() => Boolean(byClass("ns-plus-menu")), 5000, "the menu");
        const found = allElements(byClass("ns-plus-menu"));
        const seen = { buttons: found.filter((node) => node.localName === "button" && !hasClass(node, "help-toggle")).map(words),
          selects: found.filter((node) => node.localName === "select").map((node) => node.id) };
        click(byClass("ns-plus")); return seen; };
      const seen = {};
      for (const mode of ["simple", "advanced"]) {
        mount("#new/office/bakery", { mode });
        await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
        seen[mode] = { above: Boolean(byClass("ns-composer-context")), welcome: await menu() };
        click(area("Menú"));
        await send("Sopa y pan");
        await ready();
        seen[mode].later = await menu();
      }
      await waitUntil(() => Boolean(named("Chat limpio")), 5000, "the clean chat");
      click(named("Chat limpio"));
      await waitUntil(() => said().length === 0 && areas().length === 2, 5000, "a clean start");
      console.log(JSON.stringify(seen));
    """)
    toggle, texts = "Lo que sabe hacer la oficina", "Agregar textos"   # OFA-T26: the texts that a person adds, the only new entry
    assert out["simple"] == {"above": False, "welcome": {"buttons": [toggle, texts, "Seguir un trabajo", "Ayuda"], "selects": ["ns-office-select"]},
                             "later": {"buttons": [toggle, texts], "selects": ["ns-office-select"]}}
    assert out["advanced"]["above"] is False and out["advanced"]["welcome"]["selects"] == ["ns-office-select", "ns-mode-select"]
    assert {toggle, "Usar un flujo guiado", "Seguir un trabajo", "Ayuda"} <= set(out["advanced"]["welcome"]["buttons"])


@needs_node
def test_the_list_of_areas_opens_and_closes_from_plus():
    out = page("""
      const toggle = async () => { click(byClass("ns-plus")); await waitUntil(() => Boolean(byClass("ns-office-workflows-toggle")), 5000, "the entry");
        const node = byClass("ns-office-workflows-toggle"); const seen = [node.getAttribute("aria-expanded"), node.getAttribute("aria-controls")];
        click(node); await pause(); return [...seen, areas().length, Boolean(byClass("ns-plus-menu"))]; };
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      const seen = [await toggle(), await toggle()];
      const id = byId("ns-office-workflows") !== undefined;
      click(area("Menú"));
      await send("Sopa y pan");
      await ready();
      const inSummary = areas().length;
      seen.push(await toggle());
      click(area("Pedidos"));
      await waitUntil(() => tagName() === "Pedidos", 5000, "the other area");
      console.log(JSON.stringify({ seen, id, inSummary, still: Boolean(summary()) }));
    """)
    assert out["seen"] == [["true", "ns-office-workflows", 0, False], ["false", "ns-office-workflows", 2, False],
                           ["false", "ns-office-workflows", 2, False]]
    assert out["id"] is True and out["inSummary"] == 0 and out["still"] is True


# --- the page of one area, a saved conversation and the commands ---------------------------------------------------------

@needs_node
def test_the_page_of_an_area_starts_with_it_chosen_and_the_text_survives_leaving_it():
    out = page("""
      mount("#new/office/bakery/orders");
      await waitUntil(() => Boolean(tag()), 5000, "the tag");
      const head = byClass("ns-where").textContent;
      type("Las entregas del lunes");
      await pause();
      click(allElements(tag()).find((node) => node.localName === "button"));
      await waitUntil(() => location.hash === "#new/office/bakery" && allByClass("ns-area-what").length === 2, 5000, "the whole office");
      console.log(JSON.stringify({ head, tag: Boolean(tag()), box: box().value }));
    """)
    assert "Panadería Luz" in out["head"] and "Pedidos (Normal)" in out["head"]
    assert out["tag"] is False and out["box"] == "Las entregas del lunes"


@needs_node
def test_a_conversation_held_by_a_review_comes_back_the_same():
    out = page("""
      const before = answer;
      answer = (call, options) => (call.path === "/gui/api/new-session/interpret"
        ? reply({ source: "keywords", reason: "secret_review_required", approval_id: "apr-1", proposal: null }) : before(call, options));
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      await send("Hola, buenos días");
      await waitUntil(() => root.textContent.includes(t("new_session.secret_review_notice")), 5000, "the review");
      const held = { said: said(), box: box().value, title: byClass("ns-title").textContent };
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas again");
      const back = { said: said(), box: box().value, title: byClass("ns-title").textContent };
      console.log(JSON.stringify({ held, back, notice: root.textContent.includes(t("new_session.secret_review_notice")) }));
    """)
    assert out["held"] == out["back"] and out["back"]["box"] == "Hola, buenos días" and out["notice"] is True


@needs_node
def test_the_commands_of_the_box_never_name_a_workflow_in_an_office():
    out = page("""
      const seen = {};
      for (const command of ["/ayuda", "/workflow", "/continuar"]) {
        mount("#new/office/bakery");
        await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
        await send(command);
        await waitUntil(() => said().length === 2, 5000, "the answer to " + command);
        await pause();
        seen[command] = { said: said()[1], areas: areas().length, text: said()[1] + (byClass("ns-suggest")?.textContent || "") };
      }
      console.log(JSON.stringify(seen));
    """)
    assert out["/workflow"]["said"] == "¿Quién lo prepara?" and out["/workflow"]["areas"] == 2
    for command, seen in out.items():
        assert not [word for word in (*HIDDEN_WORDS, "flujo") if word in seen["text"].lower()], (command, seen)


# --- the pure models -------------------------------------------------------------------------------------------------

@needs_node
def test_who_takes_a_request():
    out = node("""
      i.setLanguage("en");
      const detail = { areas: [{ id: "menu", name: "Menu" }, { id: "orders", name: "Orders" }] };
      const entries = [{ id: "draft", bundle: "b__menu", description: "Write the dishes of the week." }, { id: "draft", bundle: "b__orders", description: "Sort the deliveries." }];
      const choices = o.officeChoices({ officeId: "b", areas: detail.areas, entries, simple: true });
      const who = (text, interpretation = null, list = choices) => o.routeRequest(text, list, interpretation)?.choice.label || null;
      const model = (bundle, id = "draft") => ({ source: "model", proposal: { workflow_id: id, bundle, inputs: { size: "big" } } });
      const nameless = o.officeChoices({ officeId: "b", areas: [{ id: "menu" }], entries: entries.slice(0, 1), simple: true });
      const flows = (simple) => o.officeChoices({ officeId: "b", areas: detail.areas.slice(0, 1), simple,
        entries: [entries[0], { id: "price_list", bundle: "b__menu", description: "" }] }).map((item) => [item.name, item.flow]);
      console.log(JSON.stringify({ labels: choices.map((item) => item.label), name: who("orders please"), both: who("write the deliveries"),
        none: who("hello"), empty: who(""), model: who("hello", model("b__orders")), unknown: who("hello", model("b__other")),
        one: who("hello", null, choices.slice(0, 1)), only: o.routeRequest("hello", choices.slice(0, 1), null).line,
        plain: o.routeRequest("orders", [choices[0], { ...choices[1], description: "" }], null).line,
        inputs: o.routeRequest("hello", choices, model("b__orders")).inputs, nameless: nameless[0].label, simple: flows(true), advanced: flows(false) }));
    """)
    assert out["labels"] == ["Menu", "Orders"] and out["name"] == "Orders" and out["model"] == "Orders" and out["one"] == "Menu"
    assert out["both"] is None and out["none"] is None and out["empty"] is None and out["unknown"] is None
    assert out["only"] == "I'm passing it to Menu, because it takes care of this: Write the dishes of the week."
    assert out["plain"] == "I'm passing it to Orders, because it is the closest to what you ask for."
    assert out["inputs"] == {"size": "big"} and out["nameless"] == "Unnamed area"
    assert out["simple"] == [["Menu", ""], ["Menu", "Price list"]] and out["advanced"] == [["Menu", "Draft"], ["Menu", "Price list"]]


@needs_node
def test_the_project_of_an_office_is_always_a_valid_answer():
    out = node("""
      i.setLanguage("en");
      const ok = (value) => { const last = m.buildQuestions({ inputs: [] }).at(-1); return m.validateAnswer(last, value).value === value; };
      const names = [o.officeProject("Mine", "Bakery"), o.officeProject("", "Bakery"), o.officeProject("  ", "B"), o.officeProject("", "x".repeat(300))];
      console.log(JSON.stringify({ names: names.map((name) => name.slice(0, 12)), valid: names.map(ok) }));
    """)
    assert out["names"][:3] == ["Mine", "Bakery", "Office B"] and out["valid"] == [True] * 4


@needs_node
def test_a_request_that_no_input_takes_is_said_and_not_lost_silently():
    out = node("""
      i.setLanguage("en");
      const spec = { inputs: [{ name: "size", label: "Size", type: "choice", choices: ["s", "l"], required: true }] };
      const state = m.reduce(m.createConversation(), { type: "office_pick", workflow: { id: "draft", bundle: "b__menu", name: "Menu" }, spec,
        request: "Soup", echo: "Soup", line: "Line.", project: "Bakery", inputs: { size: "XXL" } });
      console.log(JSON.stringify({ said: state.messages.map((item) => item.text), phase: state.phase, size: state.answers.size || "" }));
    """)
    assert out["phase"] == "ask" and out["size"] == ""
    assert out["said"][:3] == ["Soup", "Line.", "Menu does not take a written request, so your text is not sent."]


# --- add-on (a): no id of a flow in the chat nor in the title of the summary ---------------------------------------------

@needs_node
@pytest.mark.parametrize("lang, line, title", [("en", "Ready to start: Write draft.", "Ready to launch: Write draft"),
                                               ("es", "Listo para iniciar: Write draft.", "Listo para lanzar: Write draft")])
def test_outside_an_office_the_chat_and_the_summary_use_the_readable_name(lang, line, title):
    out = node(f"""
      i.setLanguage({json.dumps(lang)});
      const spec = {{ inputs: [{{ name: "text", label: "Text", type: "text", required: true }}] }};
      let state = m.reduce(m.createConversation(), {{ type: "pick", workflow: {{ id: "write_draft", bundle: null }}, spec, project: "" }});
      state = m.reduce(state, {{ type: "send", text: "Soup", catalog: [] }});
      state = m.reduce(state, {{ type: "send", text: "Bakery", catalog: [] }});
      console.log(JSON.stringify({{ last: state.messages.at(-1).text, title: i.t("new_session.ready_to_launch", {{ workflow: m.workflowTitle(state.workflow) }}),
        named: m.workflowTitle({{ id: "write_draft", name: "Menú" }}) }}));
    """)
    assert out["last"] == line and out["title"].startswith(title) and out["named"] == "Menú"


@needs_node
def test_the_summary_of_an_office_names_the_area_also_with_an_error():
    out = page("""
      mount("#new/office/bakery");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      click(area("Menú"));
      await send("Sopa y pan");
      await waitUntil(() => Boolean(summary()) && allByClass("message", summary()).length > 0, 5000, "the error");
      console.log(JSON.stringify({ title: byClass("ns-confirm-title").textContent.trim(), said: said() }));
    """, {**BAKERY, "preview_error": True})
    assert out["title"] == "Menú" and not [line for line in out["said"] if line.startswith("Listo")]


# --- add-on (b): an app that gives no list of models uses its own ----------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang, label, levels, note", [("en", "App's default", ["Low", "High"], "This model does not have Normal. It uses Low."),
                                                      ("es", "Modelo de la app", ["Bajo", "Alto"], "Este modelo no tiene Normal. Se usa Bajo.")])
def test_an_app_without_a_list_of_models_offers_its_own(lang, label, levels, note):
    out = node(f"""
      i.setLanguage({json.dumps(lang)});
      const ctx = (id, extra = {{}}) => ({{ executorId: id, models: [], efforts: ["low", "high"], wanted: "medium", available: true, selected: {{ executorId: id, model: "", effort: "" }}, ...extra }});
      const claude = ctx("claude_cli");
      console.log(JSON.stringify({{ panel: m.executorPanel(claude).models, efforts: m.executorPanel(claude).efforts.map((item) => [item.label, item.checked]), note: m.executorPanel(claude).note,
        parts: m.executorChoiceParts(claude), model: m.pickExecutorChoice(claude, "model", ""), effort: m.pickExecutorChoice(claude, "effort", "high"),
        usable: m.usableModel(claude, ""), plain: m.pickExecutorChoice(ctx("claude_cli", {{ efforts: [] }}), "model", ""),
        copilot: [m.usableModel(ctx("copilot_cli"), ""), m.pickExecutorChoice(ctx("copilot_cli"), "model", ""), m.executorChoiceParts(ctx("copilot_cli")), m.executorPanel(ctx("copilot_cli")).models, m.pickExecutorChoice(ctx("copilot_cli"), "effort", "high")],
        off: m.usableModel(ctx("claude_cli", {{ available: false }}), ""), listed: m.usableModel(ctx("claude_cli", {{ models: ["a"] }}), ""),
        body: m.executorLaunchBody("Hi", "claude_cli", "", "").model }}));
    """)
    assert out["panel"] == [{"value": "", "label": label, "checked": True}]
    assert out["efforts"] == [[levels[0], True], [levels[1], False]] and out["note"] == note
    assert out["parts"] == [label, levels[0]] and out["model"] == {"model": "", "effort": "low", "level": "", "done": False}
    assert out["effort"] == {"model": "", "effort": "high", "level": "high", "done": True}
    assert out["plain"] == {"model": "", "effort": "", "level": "", "done": True}
    assert out["usable"] is True and out["off"] is False and out["listed"] is False and out["body"] is None
    assert out["copilot"] == [False, None, [], [], None]


APPS = {**BAKERY, "connections": [{"id": "claude_cli", "enabled": True, "available": True}, {"id": "copilot_cli", "enabled": True, "available": True}],
        "executors": [{"executor_id": "claude_cli", "available": True, "models": [], "efforts": []},
                      {"executor_id": "copilot_cli", "available": True, "models": [], "efforts": []}]}


@needs_node
def test_a_message_goes_to_an_app_that_gives_no_list_of_models():
    out = page("""
      const before = answer;
      answer = (call, options) => (call.path === "/gui/api/executors/launch" ? reply({ detail: { code: "x", message: "x", details: {} } }, 500) : before(call, options));
      mount("#new");
      await waitUntil(() => byId("ns-executor-trigger")?.getAttribute("title") === "Claude · Modelo de la app", 5000, "the app and its own model");
      const pill = byId("ns-executor-trigger").textContent.trim();
      await send("Hola");
      await waitUntil(() => posts("/gui/api/executors/launch").length === 1, 5000, "the launch");
      console.log(JSON.stringify({ pill, body: posts("/gui/api/executors/launch")[0].body }));
    """, APPS)
    assert out["pill"] == "Claude"
    assert out["body"]["executor_id"] == "claude_cli" and out["body"]["model"] is None and out["body"]["effort"] is None


@needs_node
def test_the_confirmation_names_the_model_of_the_app():
    folder = {"id": "f1", "name": "site", "path": "D:/site", "available": True, "permission": "write", "warnings": []}
    out = page("""
      storage.getItem = (key) => (key.includes("folder") ? "f1" : null);
      mount("#new");
      await waitUntil(() => byId("ns-executor-trigger")?.getAttribute("title") === "Claude · Modelo de la app", 5000, "the app and its own model");
      await pause(150);
      await send("Hola");
      await waitUntil(() => answers().some((row) => row[0] === "Modelo"), 5000, "the confirmation");
      console.log(JSON.stringify({ model: answers().find((row) => row[0] === "Modelo")[1], launches: posts("/gui/api/executors/launch").length }));
    """, {**APPS, "folders": [folder]})
    assert out == {"model": "Modelo de la app", "launches": 0}


@needs_node
def test_copilot_without_a_model_still_cannot_send():
    out = page("""
      mount("#new");
      await waitUntil(() => Boolean(byId("ns-executor-trigger")) || Boolean(byClass("ns-no-app")), 5000, "the screen");
      await pause(200);
      if (byId("ns-composer-input")) type("Hola");
      await pause();
      if (byClass("ns-composer")) byClass("ns-composer").emit("submit", { target: byClass("ns-composer") });
      await pause(150);
      console.log(JSON.stringify({ launches: posts("/gui/api/executors/launch").length }));
    """, {**APPS, "connections": APPS["connections"][1:], "executors": APPS["executors"][1:]})
    assert out == {"launches": 0}


# --- second round: what three readers of the page found ---------------------------------------------------------------------

# What a browser has and the fake DOM does not: ids, a query by class, the scroll it was asked for and the focus that goes with
# a removed node.
KIT = r"""
  document.addEventListener ??= () => {}; document.removeEventListener ??= () => {}; window.scrollTo ??= () => {};
  document.getElementById = (id) => byId(id) || null;
  FakeNode.prototype.querySelector = function (selector) { const name = /^\.([\w-]+)$/.exec(selector)?.[1]; return allElements(this).find((node) => hasClass(node, name)) || null; };
  FakeNode.prototype.querySelectorAll = () => [];
  const scrolls = [];
  FakeNode.prototype.scrollIntoView = function () { scrolls.push(this.getAttribute("class")); };
  let active = null;
  Object.defineProperty(document, "activeElement", { configurable: true, get: () => active || document.body, set: (node) => { active = node; } });
  const holds = (node) => { for (let at = active; at; at = at.parentNode) if (at === node) return true; return false; };
  for (const name of ["insertBefore", "appendChild", "removeChild"]) { const own = FakeNode.prototype[name];
    FakeNode.prototype[name] = function (node, ...rest) { if ((name === "removeChild" || node.parentNode) && holds(node)) active = null; return own.call(this, node, ...rest); }; }
  const slow = (match, ms) => { const before = answer; answer = async (call, options) => { if (match(call)) await pause(ms); return before(call, options); }; };
  const fail = (match, message = "boom") => { const before = answer; answer = (call, options) => (match(call) ? reply({ detail: { code: "x", message, details: {} } }, 500) : before(call, options)); };
  const open = async (count = 2, hash = "#new/office/bakery", options = {}) => { mount(hash, options);
    await waitUntil(() => allByClass("ns-area-what").length === count && !areas()[0].disabled, 5000, "the areas"); await pause(); };
  const plus = async (entry = "") => { click(byClass("ns-plus")); await waitUntil(() => Boolean(byClass("ns-plus-menu")), 5000, "the menu"); if (entry) { click(named(entry)); await pause(); } };
  const removeTag = () => click(allElements(tag()).find((node) => node.localName === "button"));
  const free = () => waitUntil(() => !box().disabled, 5000, "the box is free: " + said().join(" | "));
  const who = async (text) => { await send(text); await waitUntil(() => said().at(-1) === "¿Quién lo prepara?" && !box().disabled, 5000, "who prepares it"); };
  const order = () => posts("/gui/api/runs/preview").at(-1)?.body.inputs.request;      // OFA-T19: the summary of an office does not repeat it
  const title = () => words(byClass("ns-confirm-title")).replace("Listo para lanzar:", "").replace(/·.*/, "").trim();
  const look = () => ({ said: said(), box: box()?.value, tag: tag() ? tagName() : "", title: summary() ? title() : "", order: summary() ? order() : "" });
  const launchable = () => waitUntil(() => Boolean(named("Empezar")) && !named("Empezar").disabled, 5000, "it can be launched");
  const launched = async () => { await launchable(); windowListeners.get("hashchange")?.clear(); click(named("Empezar"));
    await waitUntil(() => posts("/gui/api/runs").length === 1, 5000, "the run"); return posts("/gui/api/runs")[0].body; };
  const NOTHING = { source: "keywords", reason: "no_match", proposal: null };
  const CLOUD = { ...NOTHING, reason: "cloud_confirmation_required", model: "nube-1" }, SECRET = { ...NOTHING, reason: "secret_review_required", approval_id: "apr-1" };
  const read = (pick) => { const before = answer; answer = (call, options) => (call.path === "/gui/api/new-session/interpret" ? pick(call.body) : before(call, options)); };
  const asked = () => posts("/gui/api/new-session/interpret").length;
  const submit = () => byClass("ns-composer").emit("submit", { target: byClass("ns-composer") });
  const blocks = () => root.childNodes[0].childNodes.filter((node) => node.nodeType === 1);
"""
TWO_FLOWS = {**BAKERY, "inputs": {"menu/price_list": flow("Prepara la lista de precios."), "menu/weekly_menu": flow("Escribe los platos de la semana."),
                                  "orders/draft": BAKERY["inputs"]["orders/draft"]}}
ADDED = "Lo sumé a tu pedido. Para pedir otra cosa, usa «Chat limpio»."
CHECK_SUMMARY = "Para seguir, usa los botones del resumen."
UNCHANGED = "No cambié tu pedido. Escribe qué corregir, usa «Cambiar», o «Chat limpio» para pedir otra cosa."


def kit(steps: str, office: dict = BAKERY) -> dict:
    return page(KIT + steps, office)


@needs_node
@pytest.mark.parametrize("how", ["follow", "back", "exec"])
def test_going_from_a_run_to_the_office_opens_it_with_the_text(how):
    # Without mounting again: OFA-T19 sends a new text to the same office this way, and it is also Back after «Empezar».
    out = kit("""
      const { saveFollowUpDraft } = await import(__THREAD__);
      const before = answer;
      answer = (call, options) => (/run-1/.test(call.path) ? reply({ detail: { code: "not_found", message: "x", details: {} } }, 404) : before(call, options));
      mount(__HOW__ === "exec" ? "#new/exec/run-1" : "#new/run/run-1");
      await pause(200);
      if (__HOW__ === "follow") saveFollowUpDraft({ fromRunId: "run-1", projectName: "Sitio", followUpText: "Ordena las entregas del martes" });
      location.hash = "#new/office/bakery";
      await waitUntil(() => location.hash === "#new" || allByClass("ns-area-what").length === 2, 5000, "the office");
      await pause(100);
      const seen = { hash: location.hash, office: Boolean(byClass("ns-office-chat")), box: box().value, focus: document.activeElement === box() };
      if (box().value) { byClass("ns-composer").emit("submit", { target: byClass("ns-composer") }); await ready(); }
      console.log(JSON.stringify({ ...seen, project: summary() ? (await launched()).project_name : "" }));
    """.replace("__THREAD__", json.dumps((JS / "thread-model.js").as_uri())).replace("__HOW__", json.dumps(how)))
    follow = how == "follow"
    assert out == {"hash": "#new/office/bakery", "office": True, "box": "Ordena las entregas del martes" if follow else "",
                   "focus": True, "project": "Sitio" if follow else ""}


@needs_node
def test_what_a_new_text_does_with_the_request_that_is_there():
    out = node("""
      i.setLanguage("es");
      const areas = [{ id: "menu", name: "Menú" }, { id: "orders", name: "Pedidos" }, { id: "web", name: "Revisión web" }, { id: "review", name: "Revisión" }];
      const entry = (area, id, description) => ({ id, bundle: "b__" + area, description });
      const flows = [entry("menu", "draft", "Escribe los platos de la semana."), entry("orders", "draft", "Ordena las entregas a clientes."),
        entry("web", "draft", "Revisa una página."), entry("review", "draft", "Corrige un texto.")];
      const choices = o.officeChoices({ officeId: "b", areas, entries: flows });
      const two = o.officeChoices({ officeId: "b", areas, entries: [...flows.slice(1), entry("menu", "price_list", "Prepara precios."), entry("menu", "weekly_menu", "Escribe platos.")] });
      const spec = { inputs: [{ name: "size", type: "choice", choices: ["corto", "largo"], required: false }, { name: "request", label: "Encargo", type: "long_text", required: true }] };
      const asked = m.reduce(m.createConversation(), { type: "office_ask", text: "Algo para el lunes", echo: "Algo para el lunes" });
      const summary = (area = "menu", request = "Sopa y pan") => m.reduce(m.createConversation(), { type: "office_pick", spec, request, project: "Luz",
        workflow: { id: "draft", bundle: "b__" + area, name: "x" }, inputs: { size: "corto" } });
      const turn = (conversation, text, { list = choices, chosen = null, read = null, single = false } = {}) => {
        const found = o.officeTurn(text, { conversation, choices: list, chosen, single }, read);
        return found && { ...(found.choice ? { to: found.choice.label } : {}), ...(found.only ? { only: found.only.label } : {}), ...("request" in found ? { request: found.request } : {}), ...(found.ask ? { ask: true } : {}),
          ...(found.notice ? { notice: found.notice } : {}), ...(found.inputs?.size ? { size: found.inputs.size } : {}), ...(found.area ? { tag: true } : {}) };
      };
      const all = (conversation, texts, options) => Object.fromEntries(texts.map((text) => [text, turn(conversation, text, options)]));
      console.log(JSON.stringify({
        asked: all(asked, ["pedidos", "Pedidos.", "Pedidos, por favor", "que lo haga Pedidos y sin gluten", "Revisión web", "Menú o Pedidos", "no sé", "ordena las entregas"]),
        flows: all(asked, ["Menú", "el menú de siempre", "Menú · Price list"], { list: two }),
        asked_same: all(asked, ["ok", "Sí, gracias", "no", "cancela"]),
        refused: { ...all(asked, ["Pedidos no", "no quiero que sea Pedidos"]), ...all(summary("orders"), ["Pedidos no", "No quiero Pedidos", "Menú no", "no, not Menú",
          "Menú mejor no", "Do not use Menú"]) },
        first: all(m.createConversation(), ["Pedidos", "Menú", "Price list", "Weekly menu"], { list: two }),
        first_chosen: all(m.createConversation(), ["Pedidos"], { chosen: choices[0] }),
        yes: all(summary(), ["ok", "Sí, adelante", "dale", "¡Lánzalo!", "yes", "Go ahead, please", "Menú"]),
        no: all(summary(), ["no", "No, gracias", "mejor no", "cancela", "Cancelar", "¡Olvídalo!", "Empezar de nuevo", "Chat limpio", "never mind", "Cancel", "Start over"]),
        named: all(summary(), ["Pedidos", "que lo haga Pedidos", "No, mejor Revisión web", "Que lo prepare Pedidos", "Mejor pásaselo a Pedidos", "No, pásaselo a Pedidos"]),
        named_two: all(summary("orders"), ["Menú"], { list: two }),
        more: all(summary(), ["Que sea más corto", "sí, pero sin gluten", "y pedidos", "para pedidos", "con la lista de Pedidos", "en una página", "Pedidos, pero no muy largo",
          "no olvides el pan"]),
        other: all(summary(), ["Ordena las entregas a clientes del martes"]),
        chosen: all(summary(), ["Ordena las entregas a clientes del martes", "Pedidos"], { chosen: choices.find((choice) => choice.area === "menu") }),
        unread: ["ok", "Pedidos", "no", "Que sea más corto", "y pedidos"].map((text) => o.officeTurn(text, { conversation: summary(), choices, chosen: null, single: false }) === null),
        edited: turn(m.reduce(m.reduce(m.reduce(summary(), { type: "edit" }), { type: "send", text: "corto" }), { type: "send", text: "Arroz" }), "y pan") }));
    """)
    kept = "Algo para el lunes"
    assert out["asked"] == {
        "pedidos": {"to": "Pedidos", "request": kept}, "Pedidos.": {"to": "Pedidos", "request": kept},
        "Pedidos, por favor": {"to": "Pedidos", "request": kept + "\nPedidos, por favor"},
        "que lo haga Pedidos y sin gluten": {"to": "Pedidos", "request": kept + "\nque lo haga Pedidos y sin gluten"},
        "Revisión web": {"to": "Revisión web", "request": kept},                      # «Revisión» is part of its name, not another area
        "Menú o Pedidos": {"ask": True, "request": kept + "\nMenú o Pedidos"}, "no sé": {"ask": True, "request": kept + "\nno sé"},
        "ordena las entregas": {"to": "Pedidos", "request": kept + "\nordena las entregas"}}
    assert set(map(json.dumps, out["asked_same"].values())) == {json.dumps({"request": kept, "ask": True})}      # not a part of the work
    assert out["refused"] == {                                 # an area the person does not want is never the chosen one
        "Pedidos no": {"ask": True, "request": "Sopa y pan"}, "No quiero Pedidos": {"ask": True, "request": "Sopa y pan"},
        "Menú no": {"ask": True, "request": "Sopa y pan"}, "no, not Menú": {"ask": True, "request": "Sopa y pan"},
        "Menú mejor no": {"ask": True, "request": "Sopa y pan"}, "Do not use Menú": {"ask": True, "request": "Sopa y pan"},
        "no quiero que sea Pedidos": {"ask": True, "request": kept + "\nno quiero que sea Pedidos"}}
    assert out["first"] == {"Pedidos": {"only": "Pedidos"}, "Menú": {"ask": True, "request": ""},
                            "Price list": {"only": "Menú · Price list"}, "Weekly menu": {"only": "Menú · Weekly menu"}}
    assert out["first_chosen"] == {"Pedidos": {"only": "Pedidos"}}
    assert set(map(json.dumps, out["no"].values())) == {json.dumps({"notice": UNCHANGED})}
    assert out["flows"] == {"Menú": {"ask": True, "request": kept}, "el menú de siempre": {"ask": True, "request": kept + "\nel menú de siempre"},
                            "Menú · Price list": {"to": "Menú · Price list", "request": kept}}
    assert set(map(json.dumps, out["yes"].values())) == {json.dumps({"notice": CHECK_SUMMARY})}
    assert out["named"] == {"Pedidos": {"to": "Pedidos", "request": "Sopa y pan", "tag": True},
                            "que lo haga Pedidos": {"to": "Pedidos", "request": "Sopa y pan", "tag": True},
                            "No, mejor Revisión web": {"to": "Revisión web", "request": "Sopa y pan", "tag": True},
                            "Que lo prepare Pedidos": {"to": "Pedidos", "request": "Sopa y pan", "tag": True},
                            "Mejor pásaselo a Pedidos": {"to": "Pedidos", "request": "Sopa y pan", "tag": True},
                            "No, pásaselo a Pedidos": {"to": "Pedidos", "request": "Sopa y pan", "tag": True}}
    assert out["named_two"] == {"Menú": {"ask": True, "request": "Sopa y pan"}}
    for text, turn in out["more"].items():                     # the same area, and what it already knew
        assert turn == {"to": "Menú", "request": "Sopa y pan\n" + text, "size": "corto"}, text
    wanted = "Ordena las entregas a clientes del martes"
    added = {wanted: {"to": "Menú", "request": "Sopa y pan\n" + wanted, "size": "corto"}}
    assert out["other"] == added                               # also when it sounds like another area: nothing the person asked for is lost
    assert out["chosen"] == {**added,
                             "Pedidos": {"to": "Pedidos", "request": "Sopa y pan", "tag": True}}
    assert out["unread"] == [False] * 5                        # with the summary open no model is asked
    assert out["edited"]["request"] == "Arroz\ny pan"          # what «Cambiar» left, not the first text


@needs_node
def test_an_answer_that_is_not_a_name_stays_with_the_first_text():
    out = kit("""
      await open();
      await who("Hola, necesito algo para el lunes");
      await who("es para una boda");
      type("sin gluten");
      await pause();
      click(area("Menú"));
      await ready();
      console.log(JSON.stringify(look()));
    """)
    assert out["order"] == "Hola, necesito algo para el lunes\nes para una boda\nsin gluten" and out["box"] == "" and out["title"] == "Menú"
    assert out["said"][-3:] == ["> sin gluten", "Se lo paso a Menú, el área que elegiste.", "Listo para iniciar: Menú."]


@needs_node
def test_naming_an_area_of_two_jobs_asks_which_one_and_keeps_the_text():
    out = kit("""
      await open(3);
      await who("Hola, buenos días");
      await who("Menú");
      click(areas().find((node) => byClass("ns-area-flow", node)?.textContent === "Price list"));
      await ready();
      console.log(JSON.stringify(look()));
    """, TWO_FLOWS)
    assert out["order"] == "Hola, buenos días" and out["title"].startswith("Menú")


@needs_node
@pytest.mark.parametrize("lang, line", [("es", CHECK_SUMMARY), ("en", "To go on, use the buttons of the summary.")])
def test_a_yes_in_the_summary_changes_nothing_and_starts_nothing(lang, line):
    out = kit(f"""
      await open(2, "#new/office/bakery", {{ lang: "{lang}" }});
      await send("Ordena las entregas del martes");
      await ready();
      const before = calls.length;
      await send("sí, adelante");
      await free(); await pause(100);
      console.log(JSON.stringify({{ ...look(), calls: calls.slice(before).map((call) => call.path), focus: document.activeElement === box() }}));
    """)
    assert out["said"][-2:] == ["> sí, adelante", line] and out["order"] == "Ordena las entregas del martes"
    assert out["calls"] == [] and out["box"] == "" and out["focus"] is True


@needs_node
@pytest.mark.parametrize("chosen", [True, False])
def test_a_correction_is_added_to_the_request_and_asks_nothing_again(chosen):
    office = {**BAKERY, "inputs": {**BAKERY["inputs"], "orders/draft": flow("Ordena las entregas a clientes.", REQUEST,
              {"name": "size", "label": "Tamaño", "type": "choice", "choices": ["corto", "largo"], "required": True})}}
    out = kit("""
      await open();
      CHOOSE
      await send("Ordena las entregas del martes");
      await waitUntil(() => Boolean(named("corto")), 5000, "the size");
      click(named("corto"));
      await ready();
      await send("Que sea más corto");
      await waitUntil(() => order()?.includes("más corto"), 5000, "the correction: " + said().join(" | "));
      await free();
      console.log(JSON.stringify({ ...look(), body: posts("/gui/api/runs/preview").at(-1).body, runs: posts("/gui/api/runs").length }));
    """.replace("CHOOSE", 'click(area("Pedidos"));' if chosen else ""), office)
    assert out["order"] == "Ordena las entregas del martes\nQue sea más corto" and out["body"]["inputs"]["size"] == "corto"
    assert out["said"][-3:] == ["> Que sea más corto", ADDED, "Listo para iniciar: Pedidos."] and out["runs"] == 0


@needs_node
@pytest.mark.parametrize("how", ["touch", "name", "command"])
def test_another_area_takes_the_request_of_the_summary(how):
    out = kit("""
      await open();
      click(area("Menú"));
      await send("Sopa y pan");
      await ready();
      if (__HOW__ === "touch") {
        await plus("Lo que sabe hacer la oficina");
        type("y también queso");
        await pause();
        click(area("Pedidos"));
      } else await send(__HOW__ === "name" ? "Pedidos" : "/workflow Pedidos");
      await waitUntil(() => title() === "Pedidos", 5000, "the other area");
      await free(); await pause(100);
      const seen = look();
      const blocked = [named("Empezar").disabled, words(byId("ns-blockers") || document.createElement("p"))];
      type("");
      await launchable();
      windowListeners.get("hashchange")?.clear();
      click(named("Empezar"));
      await waitUntil(() => posts("/gui/api/runs").length === 1, 5000, "the run");
      console.log(JSON.stringify({ ...seen, blocked, run: posts("/gui/api/runs")[0].body }));
    """.replace("__HOW__", json.dumps(how)))
    assert out["tag"] == out["title"] == "Pedidos" and out["order"] == "Sopa y pan"
    assert out["run"]["bundle"] == "bakery__orders" and out["run"]["inputs"] == {"request": "Sopa y pan"}
    if how == "touch":                                          # what was not sent stays in the box, and nothing starts without it
        assert out["box"] == "y también queso" and out["blocked"][0] is True and "Envía o borra lo que escribiste." in out["blocked"][1]


@needs_node
def test_an_area_that_cannot_be_opened_leaves_the_tag_and_the_summary_as_they_were():
    # OFA-T19: only advanced mode has the settings of the summary in an office.
    out = kit("""
      await open(2, "#new/office/bakery", { mode: "advanced" });
      click(area("Menú"));
      await send("Sopa y pan");
      await ready();
      const local = () => allElements(summary()).find((node) => node.localName === "input" && node.type === "checkbox");
      local().checked = true;
      local().emit("change", { target: local(), currentTarget: local() });
      await pause(100);
      fail((call) => call.path.includes("bakery__orders"));
      await plus("Lo que sabe hacer la oficina");
      click(area("Pedidos"));
      await waitUntil(() => said().at(-1).includes("Pedidos"), 5000, "the message");
      await pause(100);
      console.log(JSON.stringify({ ...look(), local: local().checked, sent: posts("/gui/api/runs/preview").at(-1).body.sensitive,
        near: words(blocks()[blocks().findIndex((node) => hasClass(node, "ns-end")) - 1]) }));
    """)
    assert out["near"] == out["said"][-1]                       # why, next to the box: the conversation is above the summary
    assert out["local"] is True and out["sent"] is True         # «local only» was for this summary, and it is still here
    assert out["tag"] == out["title"] == "Menú" and out["order"] == "Sopa y pan"


@needs_node
def test_edit_keeps_the_unsent_text_after_the_request_and_does_not_ask_the_project():
    out = kit("""
      await open();
      click(area("Menú"));
      await send("Sopa y pan");
      await ready();
      type("y también queso");
      await pause();
      click(named("Cambiar"));
      await waitUntil(() => Boolean(byClass("ns-question")), 5000, "the question");
      const editing = { box: box().value, count: words(byClass("ns-q-count")) };
      byClass("ns-composer").emit("submit", { target: byClass("ns-composer") });
      await waitUntil(() => Boolean(summary()), 5000, "the summary again: " + said().join(" | "));
      await pause(150); await launchable();
      console.log(JSON.stringify({ editing, ...look(), project: (await launched()).project_name }));
    """)
    assert out["editing"]["box"] == "Sopa y pan\ny también queso" and "1 de 1" in out["editing"]["count"]
    assert out["order"] == "Sopa y pan\ny también queso" and out["project"] == "Panadería Luz"


@needs_node
def test_edit_in_an_area_without_inputs_still_asks_the_project():
    out = node("""
      i.setLanguage("en");
      let state = m.reduce(m.createConversation(), { type: "office_pick", workflow: { id: "draft", bundle: "b__menu", name: "Menu" }, spec: { inputs: [] }, request: "Soup", project: "Bakery" });
      state = m.reduce(state, { type: "edit" });
      console.log(JSON.stringify({ progress: m.progress(state), label: m.currentQuestion(state).label }));
    """)
    assert out == {"progress": {"n": 1, "total": 1}, "label": "Project"}


@needs_node
@pytest.mark.parametrize("part", ['call.path === "/gui/api/offices"', 'call.path === "/gui/api/offices/bakery"', 'call.path.endsWith("/scene")',
                                  'call.path.includes("/workflows?bundle")', 'call.path.includes("/inputs?bundle")'])
def test_a_text_waits_until_the_areas_were_read(part):
    out = kit(f"""
      slow((call) => {part}, 500);
      mount("#new/office/bakery");
      await waitUntil(() => Boolean(box()) && !box().disabled, 5000, "the box");
      type("Ordena las entregas del martes");
      await pause(60);
      byClass("ns-composer").emit("submit", {{ target: byClass("ns-composer") }});
      await pause(120);
      const early = {{ said: said(), box: box().value, asked: posts("/gui/api/new-session/interpret").length }};
      await send("Ordena las entregas del martes");
      await ready();
      console.log(JSON.stringify({{ early, later: look() }}));
    """)
    assert out["early"] == {"said": [], "box": "Ordena las entregas del martes", "asked": 0}
    assert out["later"]["title"] == "Pedidos" and len(out["later"]["said"]) == 3


@needs_node
@pytest.mark.parametrize("part", ['call.path === "/gui/api/offices"', 'call.path === "/gui/api/offices/bakery"', 'call.path.endsWith("/scene")',
                                  'call.path.includes("/workflows?bundle")'])
def test_an_office_that_cannot_be_read_says_so_keeps_the_text_and_can_be_read_again(part):
    out = kit(f"""
      const works = answer;
      fail((call) => {part});
      mount("#new/office/bakery");
      await waitUntil(() => Boolean(named("Reintentar")), 5000, "the error and its button");
      const status = allElements(root).filter((node) => node.localName === "p" && node.getAttribute("role") === "status").map((node) => node.textContent).join("");
      const seen = {{ title: words(byClass("ns-title")), status, times: root.textContent.split("No se pudo leer la oficina:").length - 1 }};
      await send("Ordena las entregas del martes");
      await waitUntil(() => said().length > 0, 5000, "the message");
      await free();
      const failed = {{ ...look(), asked: asked() }};
      answer = works;
      click(named("Reintentar"));
      await waitUntil(() => !named("Reintentar"), 5000, "the error goes");
      const kept = box().value;
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      await pause(60);
      submit();
      await ready();
      console.log(JSON.stringify({{ seen, failed, kept, later: look(), retry: Boolean(named("Reintentar")) }}));
    """)
    failed = out["failed"]
    assert len(failed["said"]) == 1 and failed["said"][0].startswith("No se pud") and failed["box"] == "Ordena las entregas del martes"
    assert failed["asked"] == 0                                 # no model reads a text that no area can take
    assert out["seen"]["title"] in ("Oficina", "Panadería Luz") and "0 opciones" not in out["seen"]["status"] and out["seen"]["times"] <= 1
    assert out["kept"] == "Ordena las entregas del martes"
    assert out["later"]["title"] == "Pedidos" and out["later"]["order"] == "Ordena las entregas del martes" and out["retry"] is False


@needs_node
def test_an_approved_text_reaches_its_area_when_the_person_comes_back():
    out = kit("""
      const before = answer;
      answer = (call, options) => (call.path === "/gui/api/new-session/interpret"
        ? reply(call.body.approval_id ? { source: "keywords", reason: "no_match", proposal: null }
          : { source: "keywords", reason: "secret_review_required", approval_id: "apr-1", proposal: null }) : before(call, options));
      await open();
      await send("Ordena las entregas a Ana");
      await waitUntil(() => root.textContent.includes(t("new_session.secret_review_notice")), 5000, "the review");
      render(null, root);
      for (const listener of windowListeners.get("multiagent:approval-decided")) listener({ detail: { id: "apr-1", decision: "approved" } });
      slow((call) => call.path.includes("/workflows?bundle"), 200);
      mount("#new/office/bakery");
      await waitUntil(() => Boolean(summary()), 5000, "the summary");
      await ready();
      console.log(JSON.stringify({ ...look(), sent: posts("/gui/api/new-session/interpret").map((call) => call.body.approval_id || ""),
        project: (await launched()).project_name }));
    """)
    assert out["title"] == "Pedidos" and out["order"] == "Ordena las entregas a Ana" and out["sent"] == ["", "apr-1"]
    assert out["project"] == "Panadería Luz" and not [line for line in out["said"] if "todavía no tiene" in line]


@needs_node
def test_a_linking_word_or_a_tie_is_not_clear():
    out = node("""
      i.setLanguage("es");
      const office = (items) => o.officeChoices({ officeId: "b", areas: items.map(([name], at) => ({ id: "a" + at, name })),
        entries: items.map(([, description], at) => ({ id: "draft", bundle: "b__a" + at, description })) });
      const team = office([["Redacción clara", "Simplificar un texto."], ["Revisión web", "Revisar una página."], ["Desarrollo web", "Corregir un error."]]);
      const shop = office([["Atención", "Responde a los clientes cuando preguntan por su pedido."], ["Informes", "Prepara informes de ventas para nuestro equipo."],
        ["Contenidos", "Escribe textos para redes, sin tecnicismos y desde cero."]]);
      const cafe = office([["Menu planning", "Write a weekly menu."], ["Orders", "Prepares the order of the week for review."], ["Notices", "Write a short notice for customers, such as opening hours."]]);
      const desk = office([["Customer care", "Answer customers when they ask about their order."], ["Reports", "Prepare sales reports for our team from your notes."]]);
      const who = (text, list) => o.routeRequest(text, list, null, false)?.choice.label || null;
      console.log(JSON.stringify({
        unclear: [who("Haz una página web nueva", team), ...["Avísame cuando esté lista la foto del local", "Organiza nuestro calendario de vacaciones",
          "Haz una receta sin azúcar", "¿Desde qué hora abrimos?"].map((text) => who(text, shop))],
        two_links: [who("Haz una receta de pan desde cero y sin azúcar", shop), who("Hazme un plan para cuando llegue nuestro equipo", shop), who("cuando", shop),
          ...["Tell me when they arrive", "Let me know when they open on Sunday", "Write a letter from our school", "Translate your message from English"].map((text) => who(text, desk))],
        still: [who("Escribe un texto para redes", shop), who("Responde a un cliente que pregunta por su pedido", shop), who("Prepare a sales report", desk), who("Answer a customer about an order", desk)],
        clear: [who("Simplificar un texto para dueños de casas", team), who("Necesito el menú de la semana", cafe), who("Write a notice about Friday hours", cafe)],
        alone: [o.routeRequest("hola", shop.slice(0, 1), null, true)?.choice.label, who("hola", shop.slice(0, 1))] }));
    """)
    assert out["unclear"] == [None] * 5 and out["clear"] == ["Redacción clara", "Menu planning", "Notices"]
    assert out["two_links"] == [None] * 7 and out["still"] == ["Contenidos", "Atención", "Reports", "Customer care"]
    assert out["alone"] == ["Atención", None]                   # one area takes everything only when the office has one


@needs_node
def test_the_clear_requests_of_the_example_offices_still_go_straight(real):
    for name in ("cafe", "school"):
        _install(real.services, real.services.offices.stage_folder(ROOT / "examples" / "offices" / name))
    asked = [("cafe", "Necesito el menú de la semana"), ("cafe", "Write a notice about Friday hours"), ("cafe", "Reply to a customer message"),
             ("school", "Write a progress note about Ana")]
    out = real.page("""
      const seen = [];
      for (const [office, text] of __ASKED__) {
        mount("#new/office/" + office);
        await waitUntil(() => areas().length > 0 && !areas()[0].disabled && allByClass("ns-area-what").length === areas().length, 8000, "the areas");
        await pause(300);
        await send(text);
        await waitUntil(() => said().length > 1 && !box().disabled, 8000, "the answer");
        seen.push(words(byClass("ns-confirm-title") || byClass("ns-question") || document.createElement("p")) || said().at(-1));
      }
      console.log(JSON.stringify(seen));
    """.replace("__ASKED__", json.dumps(asked)))
    assert [line == "¿Quién lo prepara?" for line in out] == [False] * 4, out


@needs_node
def test_one_area_left_does_not_take_what_belongs_to_the_others():
    out = kit("""
      fail((call) => call.path === "/gui/api/workflows?bundle=bakery__orders");
      await open(1);
      await who("Comparar idiomas de dos textos");
      console.log(JSON.stringify(look()));
    """)
    assert out["title"] == ""


@needs_node
def test_starting_over_waits_for_the_answer_so_the_old_request_does_not_come_back():
    out = kit("""
      await open();
      await send("Ordena las entregas del martes");
      await ready();
      slow((call) => call.path.includes("/inputs?bundle"), 400);
      await send("Que sea más corto");
      await pause(60);
      const waiting = named("Chat limpio").disabled;
      await free();
      const after = named("Chat limpio").disabled;
      click(named("Chat limpio"));
      await pause(500);
      console.log(JSON.stringify({ waiting, after, ...look() }));
    """)
    assert out["waiting"] is True and out["after"] is False and out["said"] == [] and out["title"] == ""


@needs_node
def test_the_words_of_an_office_are_true():
    out = kit("""
      const before = answer;
      answer = (call, options) => (call.path === "/gui/api/runs?limit=50" ? reply(__RUNS__) : before(call, options));
      slow((call) => call.path === "/gui/api/offices", 300);
      mount("#new/office/bakery");
      await pause(60);
      const loading = words(byClass("ns-title"));
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      const name = words(byClass("ns-title")), hint = Boolean(byClass("ns-need-hint"));
      await plus();
      const select = byId("ns-project-select");
      select.value = "Sitio";
      select.emit("change", { target: select, currentTarget: select });
      await pause();
      const none = words(byId("ns-project-select").childNodes[0]);
      click(byClass("ns-plus"));
      await pause();
      __RUNS__.length = 0;
      await plus("Seguir un trabajo");
      await waitUntil(() => root.textContent.includes(t("new_session.office_chat_no_runs")), 5000, "no jobs");
      const jobs = t("new_session.office_chat_no_runs");
      await open(1, "#new/office/bakery/orders");
      console.log(JSON.stringify({ loading, name, hint, none, jobs, area_hint: Boolean(byClass("ns-need-hint")) }));
    """.replace("__RUNS__", "projectRuns").replace("const before", 'const projectRuns = [{ id: "run-9", project_name: "Sitio", status: "completed" }];\n      const before', 1))
    assert out["loading"] == "Oficina" and out["name"] == "Panadería Luz" and out["hint"] is True and out["area_hint"] is False
    assert out["none"] == "Proyecto del tablero" and "área" not in out["jobs"]


LIMITED = {**BAKERY, "interpret": {"source": "keywords", "reason": "limit_reached", "proposal": None,
           "limit": {"code": "limit_reached", "resets_at": "2026-12-28T23:00:00Z", "target": "claude_api", "suggestions": []}}}


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_the_limit_notice_is_true_and_its_button_only_goes_to_the_box(mode):
    out = kit(f"""
      await open(2, "#new/office/bakery", {{ mode: "{mode}" }});
      await send("Ordena las entregas del martes");
      await ready();
      type("otra cosa a medias");
      await pause();
      const stays = Boolean(byClass("ns-limit-note")), before = said().length;
      active = null;
      click(named("Seguir escribiendo"));
      await pause(100);
      console.log(JSON.stringify({{ stays, notice: Boolean(byClass("ns-limit-actions")), box: box().value, title: title(), more: said().length - before, focus: document.activeElement === box() }}));
    """, LIMITED)
    assert out == {"stays": False, "notice": True, "box": "otra cosa a medias", "title": "Pedidos", "more": 0, "focus": True}


@needs_node
def test_a_question_that_blocks_the_box_is_right_above_it_and_in_view():
    office = {**BAKERY, "interpret": {"source": "keywords", "reason": "cloud_confirmation_required", "model": "nube-1", "proposal": None}}
    out = kit("""
      await open();
      await send("Ordena las entregas del martes");
      await waitUntil(() => Boolean(named("No enviar")), 5000, "the question");
      click(named("No enviar"));
      await ready();
      await pause(100);
      scrolls.length = 0;
      await send("/workflow Escribe los platos de la semana");
      await waitUntil(() => Boolean(named("No enviar")) && scrolls.includes("ns-end"), 5000, "the second question in view");
      const parts = byClass("ns-office-chat").childNodes.filter((node) => node.nodeType === 1);
      const at = (node) => parts.findIndex((part) => part === node || allElements(part).includes(node));
      console.log(JSON.stringify({ places: [at(summary()), at(named("No enviar")), at(byClass("ns-end")), at(box())], disabled: box().disabled }));
    """, office)
    summary, question, end, box = out["places"]
    assert out["disabled"] is True and summary < question and [end, box] == [question + 1, question + 2]


@needs_node
def test_the_list_of_areas_takes_the_focus_and_gives_it_back_to_the_box():
    out = kit("""
      await open();
      click(area("Menú"));
      await send("Sopa y pan");
      await ready();
      await plus("Lo que sabe hacer la oficina");
      await pause(60);
      const opened = document.activeElement === areas()[0];
      await plus("Lo que sabe hacer la oficina");
      await pause(60);
      console.log(JSON.stringify({ opened, closed: document.activeElement === box(), areas: areas().length }));
    """)
    assert out == {"opened": True, "closed": True, "areas": 0}


@needs_node
def test_each_control_says_what_it_does():
    out = kit("""
      const about = (node) => byId((node.getAttribute("aria-describedby") || "").split(" ").find((id) => id.endsWith("-hint")))?.textContent || "";
      await open();
      click(area("Menú"));
      await waitUntil(() => Boolean(tag()), 5000, "the tag");
      const remove = allElements(tag()).find((node) => node.localName === "button");
      const seen = { plus: byClass("ns-plus").getAttribute("title"), remove: remove.getAttribute("title"), name: remove.getAttribute("aria-label"), hint: about(remove) };
      await send("Sopa y pan");
      await ready();
      seen.restart = about(named("Chat limpio"));
      mount("#new", { mode: "advanced" });
      await waitUntil(() => Boolean(byClass("ns-plus")), 5000, "the box");
      seen.outside = byClass("ns-plus").getAttribute("title");
      const { localizedHelp } = await import(__HELP__);
      console.log(JSON.stringify({ ...seen, true_restart: localizedHelp("chat.restart").hint }));
    """.replace("__HELP__", json.dumps((JS / "help-text.js").as_uri())))
    assert out["plus"] == "Más opciones" and out["outside"] is None      # its own title: no hint opens over the menu
    assert out["remove"] == out["name"] == "Quitar Menú" and out["hint"] == ""
    assert out["restart"] == out["true_restart"]


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_a_question_without_a_description_does_not_name_the_pieces_inside(mode):
    office = {**BAKERY, "inputs": {**BAKERY["inputs"], "menu/draft": flow("Escribe los platos de la semana.", REQUEST,
              {"name": "who", "label": "Cliente", "type": "text", "required": True, "used_in": ["write_draft"], "prompt_line": "Cliente: {who}"})}}
    out = kit(f"""
      await open(2, "#new/office/bakery", {{ mode: "{mode}" }});
      click(area("Menú"));
      await send("Sopa y pan");
      await waitUntil(() => Boolean(byClass("ns-question")), 5000, "the question");
      console.log(JSON.stringify({{ text: words(byClass("ns-question")), described: Boolean(byId("ns-q-desc")),
        named: (box().getAttribute("aria-describedby") || "").includes("ns-q-desc") }}));
    """, office)
    simple = mode == "simple"
    assert "Cliente" in out["text"] and ("write_draft" in out["text"]) is not simple
    assert out["described"] is out["named"] is not simple


@needs_node
def test_leaving_the_area_of_the_page_keeps_the_conversation_and_its_settings():
    # OFA-T19: only advanced mode has the settings of the summary in an office.
    out = kit("""
      await open(1, "#new/office/bakery/orders", { mode: "advanced" });
      click(areas()[0]);
      await pause(60);
      const touched = { hash: location.hash, tag: tagName(), focus: document.activeElement === box() };
      await send("Las entregas del lunes");
      await ready();
      const local = () => allElements(summary()).find((node) => node.localName === "input" && node.type === "checkbox");
      local().checked = true;
      local().emit("change", { target: local(), currentTarget: local() });
      await pause(100);
      const before = said().length;
      removeTag();
      await waitUntil(() => location.hash === "#new/office/bakery" && !tag(), 5000, "the whole office");
      await pause(100);
      console.log(JSON.stringify({ touched, ...look(), same: said().length === before, local: local().checked }));
    """)
    assert out["touched"] == {"hash": "#new/office/bakery/orders", "tag": "Pedidos", "focus": True}
    assert out["same"] is True and out["order"] == "Las entregas del lunes" and out["title"] == "Pedidos" and out["local"] is True


@needs_node
@pytest.mark.parametrize("saved, linked", [("bakery", True), ("other", False)])
def test_a_folder_of_this_office_keeps_receiving_its_work(saved, linked):
    office = {**BAKERY, "folders": [{"id": "f1", "name": "site-web", "path": "D:/site", "available": True, "permission": "read", "warnings": [], "office_id": saved}]}
    out = kit("""
      storage.getItem = (key) => (key.includes("folder") ? "f1" : null);
      const before = answer;
      answer = (call, options) => (call.method === "PATCH" ? reply({ folder: { ...office.folders[0], ...call.body } }) : before(call, options));
      await open();
      await pause(100);
      click(area("Menú"));
      await send("Sopa y pan");
      await ready();
      await launchable();
      windowListeners.get("hashchange")?.clear();
      click(named("Empezar"));
      await waitUntil(() => posts("/gui/api/runs").length === 1, 5000, "the run");
      await pause(60);
      console.log(JSON.stringify({ folder: posts("/gui/api/runs")[0].body.folder_id || "", saved: calls.filter((call) => call.method === "PATCH").length }));
    """, office)
    assert out == ({"folder": "f1", "saved": 1} if linked else {"folder": "", "saved": 0})


@needs_node
def test_leaving_an_office_in_advanced_mode_keeps_the_focus_in_the_page():
    out = kit("""
      await open(2, "#new/office/bakery", { mode: "advanced" });
      await plus();
      const select = byId("ns-office-select");
      select.focus();
      select.value = "";
      select.emit("change", { target: select, currentTarget: select });
      await waitUntil(() => location.hash === "#new" && !byClass("ns-office-chat"), 5000, "the new chat");
      await pause(200);
      console.log(JSON.stringify({ focus: document.activeElement.id || document.activeElement.localName }));
    """)
    assert out == {"focus": "ns-composer-input"}


@needs_node
def test_a_short_correction_never_replaces_the_request_and_asks_no_model():
    out = kit("""
      read((body) => reply(CLOUD));
      await open();
      await send("Ordena las entregas del martes");
      await waitUntil(() => Boolean(named("No enviar")), 5000, "the question");
      click(named("No enviar"));
      await ready();
      const before = asked(), seen = [];
      for (const text of ["que sean pocas", "y platos", "no", "ok"]) {
        await send(text);
        await waitUntil(() => said().includes("> " + text), 5000, text + ": " + said().join(" | "));
        await free(); await pause(150);                         // the new request is in the preview that comes next
        seen.push([title(), order(), Boolean(named("No enviar"))]);
      }
      console.log(JSON.stringify({ seen, asked: asked() - before, said: said().slice(-4) }));
    """)
    kept = "Ordena las entregas del martes\nque sean pocas"
    assert out["seen"] == [["Pedidos", kept, False]] + [["Pedidos", kept + "\ny platos", False]] * 3
    assert out["asked"] == 0 and out["said"] == ["> no", UNCHANGED, "> ok", CHECK_SUMMARY]


@needs_node
@pytest.mark.parametrize("kind", ["CLOUD", "SECRET"])
def test_touching_an_area_answers_the_question_that_was_open(kind):
    out = kit("""
      read((body) => reply(/boda/.test(JSON.stringify(body)) ? KIND : NOTHING));
      await open();
      await who("Hola, necesito algo para el lunes");
      await send("para las entregas de una boda");
      await waitUntil(() => Boolean(named("No enviar") || named("Reenviar")), 5000, "the question");
      click(area("Menú"));
      await ready();
      await pause(100);
      console.log(JSON.stringify({ ...look(), open: Boolean(named("No enviar") || named("Reenviar")), free: !box().disabled }));
    """.replace("KIND", kind))
    assert out["title"] == "Menú" and out["order"] == "Hola, necesito algo para el lunes\npara las entregas de una boda"
    assert out["open"] is False and out["free"] is True and out["box"] == ""


@needs_node
def test_the_chat_says_that_the_person_chose_only_when_it_is_so():
    office = {**BAKERY, "areas": [{"id": "menu", "name": "Clientes"}, {"id": "orders", "name": "Redacción"}],
              "inputs": {"menu/draft": flow("Contesta quejas."), "orders/draft": flow("Escribe correos.")}}
    out = kit("""
      const seen = [];
      for (const text of ["es un correo para clientes nuevos", "Que lo haga Clientes"]) {
        await open();
        await who("Hola, necesito algo para el lunes");
        await send(text);
        await waitUntil(() => Boolean(summary()), 5000, "the summary");
        await free(); await launchable();                       // OFA-T19: the chat says «Ready» only when it can start
        seen.push(said().at(-2));
      }
      console.log(JSON.stringify(seen));
    """, office)
    assert out == ["Se lo paso a Clientes, porque se encarga de esto: Contesta quejas.", "Se lo paso a Clientes, el área que elegiste."]


@needs_node
def test_writing_only_the_name_of_an_area_first_chooses_it():
    out = kit("""
      await open();
      await send("Pedidos");
      await waitUntil(() => Boolean(tag()), 5000, "the tag");
      await free();
      const chosen = look();
      await send("Las del martes");
      await ready();
      console.log(JSON.stringify({ chosen, later: look() }));
    """)
    assert out["chosen"] == {"said": [], "box": "", "tag": "Pedidos", "title": "", "order": ""}
    assert out["later"]["title"] == "Pedidos" and out["later"]["order"] == "Las del martes"


SIZE_ONLY = {**BAKERY, "inputs": {**BAKERY["inputs"], "menu/draft": flow("Escribe los platos de la semana.",
             {"name": "size", "label": "Tamaño", "type": "choice", "choices": ["corto", "largo"], "required": True})}}


@needs_node
def test_an_area_that_takes_no_text_says_only_that_and_edit_keeps_only_what_was_written():
    out = kit("""
      await open();
      click(area("Menú"));
      await send("hola");
      await waitUntil(() => Boolean(named("corto")), 5000, "the size");
      click(named("corto"));
      await ready();
      await send("sin sal, por favor");
      await waitUntil(() => said().includes("> sin sal, por favor"), 5000, "the text");
      await free(); await pause(60);
      const answered = said().slice(said().indexOf("> sin sal, por favor") + 1);
      type("mejor largo");
      await pause();
      click(named("Cambiar"));
      await waitUntil(() => Boolean(byClass("ns-question")), 5000, "the question");
      console.log(JSON.stringify({ answered, box: box().value }));
    """, SIZE_ONLY)
    assert out["answered"] == ["Menú no recibe un encargo escrito, así que tu texto no se envía.", "Listo para iniciar: Menú."]
    assert out["box"] == "mejor largo"


PLAN = """({ source: "model", reason: "plan_suggested", proposal: null, plan_draft: { title: "Plan", goal: "x", project_name: "Panadería Luz",
        tasks: [{ id: "a", title: "Hacer el menú", workflow: "draft", bundle: "bakery__menu", inputs: { request: "x" }, depends_on: [] }] } })"""


@needs_node
def test_a_second_question_is_also_in_view():
    out = kit("""
      const queue = [CLOUD, PLAN, CLOUD];
      read(() => reply(queue.shift()));
      await open();
      await send("Quiero algo grande");
      await waitUntil(() => Boolean(named("Enviar") && named("No enviar")), 5000, "the question");
      click(named("Enviar"));
      await waitUntil(() => Boolean(byClass("plan-draft")), 5000, "the plan");
      await free(); await pause(100);
      scrolls.length = 0;
      await send("Otra cosa más");
      await waitUntil(() => Boolean(named("No enviar")), 5000, "the second question");
      await pause(300);
      console.log(JSON.stringify(scrolls));
    """.replace("PLAN", PLAN))
    assert "ns-end" in out


@needs_node
def test_the_answer_to_the_last_text_is_next_to_the_box():
    out = kit("""
      await open();
      const seen = [];
      for (const text of ["Ordena las entregas del martes", "sin sal", "ok", "no"]) {
        await send(text);
        await waitUntil(() => said().includes("> " + text) && Boolean(summary()), 5000, text);
        await free(); await pause(60);
        const parts = blocks(), at = parts.findIndex((node) => hasClass(node, "ns-end"));
        const line = parts[at - 1];
        seen.push([hasClass(line, "hint") ? words(line) : "", line.getAttribute("role") || line.getAttribute("aria-live") || "", parts.indexOf(summary()) === at - 2, hasClass(parts[at + 1], "ns-composer-shell")]);
      }
      click(named("Chat limpio")); await pause();
      console.log(JSON.stringify({ seen, after: blocks().some((node) => hasClass(node, "hint") && /Lo sumé|No cambié/.test(node.textContent)) }));
    """)
    lines = ["Se lo paso a Pedidos, porque se encarga de esto: Ordena las entregas a clientes.", ADDED, CHECK_SUMMARY, UNCHANGED]
    assert out["seen"] == [[line, "", True, True] for line in lines] and out["after"] is False


@needs_node
def test_why_nothing_is_sent_while_the_areas_are_read_can_be_seen():
    out = kit("""
      slow((call) => call.path.includes("bakery__orders") && call.path.includes("/inputs"), 600);
      mount("#new/office/bakery");
      await waitUntil(() => areas().length === 2, 5000, "the areas");
      await pause(60);
      const line = () => blocks().find((node) => node.localName === "p" && node.getAttribute("aria-live") === "polite");
      const reading = [line().textContent, hasClass(line(), "sr-only"), byClass("ns-send").disabled];
      type("Ordena las entregas");
      await waitUntil(() => !byClass("ns-send").disabled, 5000, "the areas were read");
      console.log(JSON.stringify({ reading, after: hasClass(line(), "sr-only") }));
    """)
    assert out == {"reading": ["Leyendo las opciones de la oficina…", False, True], "after": True}


@needs_node
def test_the_summary_does_not_say_that_all_is_ready_while_a_text_waits():
    out = kit("""
      await open();
      await send("Ordena las entregas del martes");
      await ready();
      await launchable();
      const line = () => words(summary()).includes(t("new_session.office_start_ready"));
      const before = line();
      type("sin sal");
      await pause();
      console.log(JSON.stringify([before, line(), words(byId("ns-blockers")).includes("Envía o borra lo que escribiste.")]));
    """)
    assert out == [True, False, True]


@needs_node
def test_a_question_of_an_office_is_announced_and_gives_the_focus_back():
    out = kit("""
      const level = () => ({ ok: false, status: 409, json: async () => ({ detail: { code: "invalid_state", message: "x", details: { reason: "office_level_required", area: "menu" } } }) });
      const ask = async (pick, button) => {
        read(pick);
        await open();
        await send("Hola, buenos días");
        await waitUntil(() => Boolean(named(button)), 5000, "the question " + button);
        const card = () => allElements(root).find((node) => hasClass(node, "ns-msg") && allElements(node).includes(named(button)));
        await waitUntil(() => document.activeElement === card(), 5000, "the focus is on the question " + button);
        const role = card().getAttribute("role"), there = document.activeElement === card();
        active = named(button);
        click(named(button));
        await waitUntil(() => !box().disabled && document.activeElement === box(), 5000, "the focus is back on the box after " + button);
        await pause(300);
        return [role, there, document.activeElement === box()];
      };
      console.log(JSON.stringify({ cloud: await ask(() => reply(CLOUD), "No enviar"), sent: await ask((body) => reply(body.confirm_cloud ? NOTHING : CLOUD), "Enviar"),
        level: await ask(level, "Cancelar"), failed: await ask(level, t("office_level.question.normal")), secret: await ask(() => reply(SECRET), "Editar mensaje") }));
    """)
    assert out == {name: ["alert", True, True] for name in ("cloud", "sent", "level", "failed", "secret")}


@needs_node
@pytest.mark.parametrize("kind, button", [("CLOUD", "No enviar"), ("SECRET", "Reenviar")])
def test_outside_an_office_the_blocks_keep_their_order_after_a_question(kind, button):
    out = kit("""
      const before = answer;
      answer = (call, options) => (call.path === "/gui/api/workflows" ? reply([{ id: "write_draft", bundle: null, description: "Escribe un borrador." }, { id: "review_text", bundle: null, description: "Revisa un texto." }])
        : before(call, options));
      read((body) => reply(body.approval_id ? NOTHING : KIND));
      mount("#new", { mode: "advanced" });
      await waitUntil(() => Boolean(box()) && !box().disabled, 5000, "the box");
      await pause(200);
      await send("Escribe una carta a mi vecino");
      await waitUntil(() => Boolean(named(BUTTON)), 5000, "the question");
      const role = allElements(root).find((node) => hasClass(node, "ns-msg") && allElements(node).includes(named(BUTTON))).getAttribute("role");
      click(named(BUTTON));
      await waitUntil(() => Boolean(byClass("ns-suggest")), 5000, "the cards");
      await pause(100);
      const at = (name) => blocks().findIndex((node) => hasClass(node, name));
      console.log(JSON.stringify({ role, order: ["ns-intro", "ns-composer-shell", "ns-chat-log", "ns-suggest", "ns-end"].map(at) }));
    """.replace("KIND", kind).replace("BUTTON", json.dumps(button)))
    assert min(out["order"]) >= 0 and out["order"] == sorted(out["order"]), out
    assert out["role"] == ("group" if kind == "CLOUD" else "alert")


TWO_OFFICES = r"""
  { const before = answer; answer = (call, options) => {
      const path = call.path;
      if (path === "/gui/api/offices") return reply({ offices: [{ id: office.id, name: office.name }, { id: "shop", name: "Taller Sol" }] });
      if (path === "/gui/api/offices/shop") return reply({ id: "shop", name: "Taller Sol", areas: [{ id: "repairs", name: "Arreglos" }] });
      if (path === "/gui/api/offices/shop/privacy") return reply({ areas: [{ id: "repairs", data_class: "non_sensitive", cloud_effective: true }] });
      if (path === "/gui/api/offices/shop/scene") return reply({ office: { id: "shop" }, areas: [{ data_class: "non_sensitive" }] });
      if (path.endsWith("bundle=shop__repairs")) return reply(path.includes("/inputs") ? office.inputs["orders/draft"] : [{ id: "draft", bundle: "shop__repairs" }]);
      if (path.includes("run-1")) return reply({ detail: { code: "not_found", message: "x", details: {} } }, 404);
      return before(call, options); }; }
  const { saveFollowUpDraft } = await import(__THREAD__);
""".replace("__THREAD__", json.dumps((JS / "thread-model.js").as_uri()))


@needs_node
@pytest.mark.parametrize("project, shown", [("Panadería Luz", "Taller Sol"), ("Sitio", "Sitio")])
def test_the_name_of_another_office_is_not_the_project_of_this_one(project, shown):
    out = kit(TWO_OFFICES + """
      mount("#new/run/run-1");
      await pause(200);
      saveFollowUpDraft({ fromRunId: "run-1", projectName: PROJECT, followUpText: "Otra versión" });
      location.hash = "#new";
      await pause(200);
      location.hash = "#new/office/shop";
      await waitUntil(() => allByClass("ns-area-what").length === 1, 5000, "the area");
      await send("Arregla una silla");
      await ready();
      console.log(JSON.stringify((await launched()).project_name));
    """.replace("PROJECT", json.dumps(project)))
    assert out == shown


@needs_node
def test_a_text_that_comes_from_a_run_finds_the_office_as_its_own_link_does():
    out = kit(TWO_OFFICES + """
      storage.getItem = (key) => (key.includes("new-session-mode") ? "single" : null);
      read(() => reply(NOTHING));
      mount("#new/run/run-1", { mode: "advanced" });
      await pause(200);
      saveFollowUpDraft({ fromRunId: "run-1", projectName: "Panadería Luz", followUpText: "Hazme otra cosa bonita" });
      location.hash = "#new/office/bakery";
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
      await pause(100);
      const picker = Boolean(byClass("ns-picker-slot"));
      submit();
      await waitUntil(() => said().at(-1) === "¿Quién lo prepara?", 5000, "the answer");
      console.log(JSON.stringify({ picker, asked: asked() }));
    """)
    assert out == {"picker": True, "asked": 1}


@needs_node
def test_a_text_held_by_a_review_only_comes_back_where_it_was_written():
    out = kit(TWO_OFFICES + """
      read((body) => reply(!body.approval_id && /Ana/.test(JSON.stringify(body)) ? SECRET : NOTHING));
      await open();
      await send("Ordena las entregas a Ana");
      await waitUntil(() => Boolean(named("Reenviar")), 5000, "the review");
      render(null, root);
      for (const listener of windowListeners.get("multiagent:approval-decided")) listener({ detail: { id: "apr-1", decision: "approved" } });
      mount("#new/office/shop");
      await waitUntil(() => allByClass("ns-area-what").length === 1, 5000, "the other office");
      await pause(200);
      const other = { ...look(), asked: asked() };
      await send("Arregla una silla");
      await ready();
      click(named("Chat limpio")); await pause();
      mount("#new/office/bakery");
      await ready(); await pause(150);
      console.log(JSON.stringify({ other, back: look() }));
    """)
    assert out["other"] == {"said": [], "box": "", "tag": "", "title": "", "order": "", "asked": 1}
    assert out["back"]["title"] == "Pedidos" and out["back"]["order"] == "Ordena las entregas a Ana"


@needs_node
def test_the_help_of_the_project_is_true_in_an_office_too():
    out = node("""
      const { localizedHelp } = await import(__HELP__);
      const read = (lang) => { i.setLanguage(lang); const entry = localizedHelp("chat.project_select"); return [entry.hint, entry.more[0]]; };
      console.log(JSON.stringify({ es: read("es"), en: read("en") }));
    """.replace("__HELP__", json.dumps((JS / "help-text.js").as_uri())))
    assert out["es"][0] == "Elige un proyecto reciente. Si no eliges, el chat te lo pregunta o usa el nombre de la oficina."
    assert out["en"][0] == "Choose a recent project. If you do not, the chat asks for it or uses the name of the office."
    assert "oficina" in out["es"][1] and "office" in out["en"][1]


def test_a_focused_control_is_never_under_the_box():
    css = " ".join((STATIC_DIR / "new-session.css").read_text(encoding="utf-8").split())
    assert ".ns-office-chat > :not(.ns-composer-shell) :is(a, button, select, input, textarea, summary) { scroll-margin-bottom: 16rem; }" in css


# --- the words -----------------------------------------------------------------------------------------------------------

@needs_node
def test_every_reason_has_words_and_both_languages_have_the_same_keys():
    out = node("""
      const en = (await import(__EN__)).default, es = (await import(__ES__)).default;
      i.setLanguage("en");
      const generic = m.fallbackReason("something else");
      console.log(JSON.stringify({ missing: Object.keys(en).filter((key) => !(key in es)).concat(Object.keys(es).filter((key) => !(key in en))),
        own: m.fallbackReason("office_not_normal") !== generic, office: Object.keys(en).filter((key) => key.startsWith("new_session.office_chat_"))
          .map((key) => en[key] + " " + es[key]) }));
    """.replace("__EN__", json.dumps((STATIC_DIR / "i18n/en/new-session.js").as_uri()))
       .replace("__ES__", json.dumps((STATIC_DIR / "i18n/es/new-session.js").as_uri())))
    assert out["missing"] == [] and out["own"] is True and len(out["office"]) >= 10
    assert not [text for text in out["office"] for word in HIDDEN_WORDS if word in text.lower()]


# --- the real page ---------------------------------------------------------------------------------------------------------

GEOMETRY = r"""(() => {
  const at = (selector) => { const node = document.querySelector(selector); return node ? node.getBoundingClientRect() : null; };
  const shell = at(".ns-office-chat > .ns-composer-shell"), last = [...document.querySelectorAll(".ns-thread .ns-msg")].at(-1)?.getBoundingClientRect();
  const targets = [...document.querySelectorAll(".ns-office-chat .ns-area, .ns-office-chat .ns-area-tag button, .ns-office-chat .ns-plus, .ns-office-chat .ns-send")]
    .filter((node) => node.getClientRects().length > 0).map((node) => node.getBoundingClientRect());
  return { over: document.documentElement.scrollWidth - innerWidth, gap: Math.round(innerHeight - shell.bottom), top: Math.round(shell.top), height: innerHeight,
    small: targets.filter((box) => box.width < 44 || box.height < 44).length, targets: targets.length, lastTop: last ? Math.round(last.top) : null,
    title: at(".ns-title").width > 0 && document.querySelector(".ns-title").scrollWidth <= document.querySelector(".ns-title").clientWidth + 1,
    scrolls: document.documentElement.scrollHeight > innerHeight + 4, focus: document.activeElement?.id || document.activeElement?.className || "" };
})()"""


# The control with the focus, when it is in the conversation: its name and how much of it is under the box.
UNDER_THE_BOX = """(() => {
  const node = document.activeElement, shell = document.querySelector(".ns-office-chat > .ns-composer-shell");
  if (!node || !shell || shell.contains(node) || !node.closest(".ns-office-chat")) return null;
  return { name: (node.textContent || node.id || node.localName).trim().slice(0, 40),
    room: Math.round(shell.getBoundingClientRect().height), under: Math.round(node.getBoundingClientRect().bottom - shell.getBoundingClientRect().top) };
})()"""


@needs_node
@needs_edge
def test_in_edge_the_box_stays_at_the_bottom_with_a_short_and_a_long_conversation(real, tmp_path):
    from tests.test_chat_switch_flow import PERSON, Edge, Page
    shots = os.environ.get("MAF_EDGE_SHOTS", "")
    edge = Edge(tmp_path / "profile")
    try:
        class Screen(Page):
            def __init__(self):
                self.edge = edge
                self.id = edge.ask("open", scripts=[
                    "try { localStorage.setItem('multiagent.gui.language', 'es') } catch (_) { /* about:blank */ }", PERSON])
                self.address = f"{real.base}/gui/#token={real.token}"

            def shot(self, name: str):
                if shots:
                    import base64
                    data = self.cdp("Page.captureScreenshot", format="png")["data"]
                    (Path(shots) / f"{name}.png").write_bytes(base64.b64decode(data))

            def key(self, name: str, code: int, modifiers: int = 0):
                for kind in ("rawKeyDown", "keyUp"):
                    self.cdp("Input.dispatchKeyEvent", type=kind, key=name, code=name, windowsVirtualKeyCode=code, modifiers=modifiers)

        screen = Screen().start()
        for width, height in ((1280, 800), (768, 1024), (375, 812)):
            screen.look(width, height, "light")
            screen.get("location.hash = '#new'")
            screen.until("Boolean(document.querySelector('.ns-composer')) && !document.querySelector('.ns-office-chat')")
            screen.get(f"location.hash = '#new/office/{OFFICE}'")
            screen.until("document.querySelectorAll('.ns-area-what').length === 4 && !document.querySelector('.ns-area').disabled")
            seen = {"open": screen.get(GEOMETRY)}
            screen.shot(f"{width}-1-abrir")
            if width == 1280:                                     # the keyboard reaches the areas from the box, and Enter chooses
                screen.until("person.ready('#ns-composer-input')")
                for _ in range(8):
                    screen.key("Tab", 9, 8)
                    if screen.get("document.activeElement.classList.contains('ns-area')"):
                        break
                assert screen.get("document.activeElement.classList.contains('ns-area')")
                screen.enter()
                screen.until("Boolean(document.querySelector('.ns-area-tag')) && document.activeElement.id === 'ns-composer-input'")
            else:
                screen.press(".ns-area")
                screen.until("Boolean(document.querySelector('.ns-area-tag'))")
            seen["chosen"] = screen.get(GEOMETRY)
            screen.shot(f"{width}-2-area-elegida")
            screen.press(".ns-area-tag button")
            screen.until("!document.querySelector('.ns-area-tag')")
            screen.write("#ns-composer-input", "Simplificar un texto para dueños de casas")
            screen.enter()
            screen.until("Boolean(document.querySelector('.ns-confirm')) && document.activeElement.id === 'ns-composer-input'")
            screen.until("[...document.querySelectorAll('.ns-confirm button')].some((node) => node.textContent.trim() === 'Empezar' && !node.disabled)")
            screen.until("(() => { const node = [...document.querySelectorAll('.ns-confirm button')].find((item) => item.textContent.trim() === 'Empezar');"
                         " return node.getBoundingClientRect().bottom <= document.querySelector('.ns-composer').getBoundingClientRect().top; })()")
            seen["short"] = screen.get(GEOMETRY)
            screen.shot(f"{width}-3-corta")
            for turn in range(6):
                text = f"Simplificar un texto {turn} " + "con una explicación larga para dueños de casas " * 6
                screen.write("#ns-composer-input", text.strip())
                screen.enter()
                screen.until(f"person.said().length === {turn + 2} && !document.querySelector('#ns-composer-input').disabled"
                             " && document.activeElement.id === 'ns-composer-input'")
            seen["long"] = screen.get(GEOMETRY)
            screen.shot(f"{width}-4-larga")
            covered, reached = [], 0                              # walking the summary with the keyboard, no control stops under the box
            screen.get("(() => { document.querySelector('.ns-confirm').focus({ preventScroll: true });"
                       " document.querySelector('.ns-confirm').scrollIntoView({ block: 'start' }); })()")
            for _ in range(30):
                screen.key("Tab", 9)
                at = screen.get(UNDER_THE_BOX)
                reached += 1 if at else 0
                if at and at["under"] > 0:
                    covered.append(at)
            assert reached >= 2 and covered == [], (width, reached, covered)      # the short summary: [Start] and [Change]
            for moment, shape in seen.items():
                where = (width, moment, shape)
                assert shape["over"] <= 0 and shape["title"] and shape["small"] == 0 and shape["targets"] >= 2, where
                assert 0 <= shape["gap"] <= 40 and shape["top"] > shape["height"] * 0.4, where
            assert seen["long"]["scrolls"] is True
            assert screen.get("document.querySelector('.ns-thread').getAttribute('role')") == "log"
        assert [entry for entry in screen.seen()["log"] if entry[0] in ("exception", "error")] == []
    finally:
        edge.close()
