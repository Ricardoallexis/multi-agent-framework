# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T14: an office run starts with the body «New session» builds, and a refused request explains itself."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from multiagent.services.office_draft import OfficeDraftServices
from test_office_install_card import _install
from test_offices_install import make_settings
from tests.test_gui_project_folders import SINGLE_MODEL_SETUP, run_folder_scene

ROOT = Path(__file__).resolve().parents[1]
JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
EFFORTS = ("medium", "high", "max")

DRAFT = {
    "name": "Web team",
    "description": "Prepares short texts for a site.",
    "areas": [{
        "name": "Clear writing", "purpose": "Explain things simply.", "asks": "What to explain.",
        "delivers": "A clear text.", "rules": ["Use short sentences."], "sensitive": False,
    }],
}


def node(script: str):
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def screen_body(entry: dict, inputs: dict, routing: dict, effort: str, sensitive: bool) -> dict:
    """The body of POST /gui/api/runs, built by the functions the screen uses."""
    state = {"workflow": entry, "inputNames": list(inputs), "answers": {**inputs, "project_name": "Office check"}}
    return node(f"""
      const m = await import({json.dumps((JS / "new-session-model.js").as_uri())});
      const state = {json.dumps(state)};
      state.answers[m.PROJECT_KEY] = state.answers.project_name;
      console.log(JSON.stringify({{ ...m.runBody(state, {{ mode: "auto", sensitive: {json.dumps(sensitive)} }}),
        routing_preferences: m.automaticEffortPreferences({json.dumps(routing)}, {json.dumps(effort)}) }}));
    """)


@pytest.fixture
def office(tmp_path):
    services = ApplicationServices.create(make_settings(tmp_path / "local"), dry_run=True,
                                          bundles={"general": ROOT / "examples" / "bundles" / "general"})
    client = TestClient(create_app(services=services), base_url="http://localhost")
    client.headers["Authorization"] = "Bearer " + ensure_token(services.settings.gui_token_file)
    yield services, client
    client.close()
    services.bundle_scans.close()
    services.runs.close()


def start(client: TestClient, entry: dict, inputs: dict, effort: str = "medium", *, sensitive: bool = True):
    """What the summary does: read the routing with a preview, then send the run with the automatic effort."""
    preview = client.post("/gui/api/runs/preview", json={
        "workflow_id": entry["id"], "bundle": entry["bundle"], "inputs": inputs, "execution_mode": "auto",
        "sensitive": sensitive, "routing_preferences": {}})
    assert preview.status_code == 200, preview.text
    body = screen_body(entry, inputs, preview.json()["routing"], effort, sensitive)
    again = client.post("/gui/api/runs/preview", json={
        key: body[key] for key in ("workflow_id", "bundle", "inputs", "execution_mode", "sensitive", "routing_preferences")})
    launched = client.post("/gui/api/runs", json={**body, "idempotency_key": f"{entry['bundle']}-{entry['id']}-{effort}"})
    return body, again, launched


@needs_node
@pytest.mark.parametrize("effort", EFFORTS)
def test_an_office_made_from_a_draft_starts_with_the_body_of_the_screen(office, effort):
    services, client = office
    package = OfficeDraftServices(services).package_bytes(DRAFT, language="en")
    _install(services, services.offices.stage_zip(package, filename="web-team.zip"))
    entry = {"id": "draft", "bundle": "web-team__clear-writing"}

    body, again, launched = start(client, entry, {"request": "Explain what the site is for."}, effort)

    assert again.status_code == 200, again.text                  # a change in the summary previews with the same effort
    assert launched.status_code == 202, launched.text
    assert body["routing_preferences"] == {}                     # none of its steps has a profile that takes an effort


@needs_node
@pytest.mark.parametrize("name", ["cafe", "school"])
def test_every_workflow_of_the_example_offices_starts(office, name):
    services, client = office
    _install(services, services.offices.stage_folder(ROOT / "examples" / "offices" / name))
    areas = [f"{name}__{area['id']}" for area in client.get(f"/gui/api/offices/{name}").json()["areas"]]
    entries = [{"id": item["id"], "bundle": bundle} for bundle in areas
               for item in client.get("/gui/api/workflows", params={"bundle": bundle}).json()]
    assert {entry["bundle"] for entry in entries} == set(areas)
    for entry in entries:
        spec = client.get(f"/gui/api/workflows/{entry['id']}/inputs", params={"bundle": entry["bundle"]}).json()
        inputs = {field["name"]: (field.get("choices") or ["Sample text."])[0] for field in spec["inputs"]}
        _, again, launched = start(client, entry, inputs)
        assert again.status_code == 200, (entry, again.text)
        assert launched.status_code == 202, (entry, launched.text)


@needs_node
def test_a_step_with_an_eco_profile_still_receives_the_effort(office):
    _, client = office
    body, again, launched = start(client, {"id": "ask_once", "bundle": "general"}, {"task": "Say hello."}, "high",
                                  sensitive=False)
    assert body["routing_preferences"] == {"answer": {"effort": "high"}}
    assert again.status_code == 200, again.text
    assert launched.status_code == 202, launched.text


@needs_node
def test_only_steps_with_a_profile_take_the_automatic_effort():
    out = node(f"""
      const m = await import({json.dumps((JS / "new-session-model.js").as_uri())});
      const efforts = ["medium", "high", "max"];
      const routing = {{ steps: [
        {{ step_id: "profiled", profile_id: "eco", status: "selected", effort_options: efforts }},
        {{ step_id: "plain", profile_id: null, status: "catalog_default", effort_options: efforts }},
        {{ step_id: "old_server", status: "catalog_default", effort_options: efforts }},
      ] }};
      console.log(JSON.stringify(m.automaticEffortPreferences(routing, "medium")));
    """)
    assert out == {"profiled": {"effort": "medium"}}


@needs_node
def test_a_refused_request_is_explained_in_both_languages():
    out = node(f"""
      const text = await import({json.dumps((JS / "text.js").as_uri())});
      const ui = await import({json.dumps((JS / "i18n.js").as_uri())});
      const refused = {{ status: 422, code: "invalid_request", details: {{}},
        message: "Step write_draft: an enabled ECO profile is required" }};
      const fields = {{ status: 422, code: "invalid_request", message: "Invalid request",
        details: {{ errors: [{{ loc: ["body", "inputs"], msg: "Field required" }}] }} }};
      const bare = {{ status: 422, code: "invalid_request", message: "invalid_request" }};
      const markup = {{ status: 422, code: "invalid_request", details: {{}}, message: "<b>bold</b>" }};
      const out = {{}};
      for (const lang of ["en", "es"]) {{
        ui.setLanguage(lang);
        out[lang] = [refused, fields, bare, markup].map(text.errorText);
      }}
      console.log(JSON.stringify(out));
    """)
    english = "The request was not accepted. Check the details and try again."
    spanish = "No se aceptó la solicitud. Revisa los datos e inténtalo de nuevo."
    for lang, sentence, label in (("en", english, "Details: "), ("es", spanish, "Detalles: ")):
        refused, fields, bare, markup = out[lang]
        assert refused == f"{sentence} {label}Step write_draft: an enabled ECO profile is required (invalid_request)"
        assert fields == f"{sentence} {label}Invalid request — Field required (invalid_request)"
        assert bare == sentence                                  # the server gave no reason: no bare code either
        assert markup.endswith(f"{label}<b>bold</b> (invalid_request)")      # a string: the caller paints it as text


# The chat, the title of the summary and the line above its button. «Not ready to launch yet» is what the error should say.
READY = {"en": ("Ready to start:", "Ready to launch:", "Ready. Nothing runs"),
         "es": ("Listo para iniciar:", "Listo para lanzar:", "Todo listo")}
START_REFUSED = {"en": "Could not start. Check the details or choose another app.",
                 "es": "No se pudo empezar. Revisa los datos o elige otra app."}
SERVER_REASON = "Step write_draft: an enabled ECO profile is required"
REFUSE = f"""
      const refused = () => reply({{ detail: {{ code: "invalid_request", message: {json.dumps(SERVER_REASON)}, details: {{}} }} }}, 422);
      const okPreview = () => reply({{ routing: {{ steps: [], catalog_models: [] }}, steps: [], missing_inputs: [], empty_optional_inputs: [] }});
"""


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("failing", ["launch", "preview"])
def test_a_refused_summary_never_says_that_it_is_ready(lang, failing):
    out = run_folder_scene(REFUSE + r"""
      const failing = "__FAILING__";
      api.routes["GET /gui/api/workflows"] = () => reply([{ id: "write_draft", description: "Write a clear text" }]);
      api.routes["GET /gui/api/workflows/write_draft/inputs"] = () => reply({ id: "write_draft", description: "Write a clear text",
        inputs: [], steps: [] });
      api.routes["POST /gui/api/new-session/interpret"] = () => reply({ source: "keywords", reason: "no_model", proposal: null });
      api.routes["POST /gui/api/runs/preview"] = failing === "preview" ? refused : okPreview;
      api.routes["POST /gui/api/runs"] = refused;
      const root = await mount("__LANG__", "advanced");
      const send = () => byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });
      type(root, "Write a clear text");
      await pause();
      send();
      await waitUntil(() => Boolean(byClass(root, "ns-card-name")), 5000, "the workflow's card");
      let card = byClass(root, "ns-card-name");
      while (card && card.localName !== "button") card = card.parentNode;
      click(card || allElements(root).find((node) => node.localName === "button" && hasClass(node, "ns-card")));
      await waitUntil(() => Boolean(byClass(root, "ns-question")), 5000, "the project question");
      type(root, "Example");
      await pause();
      send();
      await waitUntil(() => Boolean(byClass(root, "ns-confirm")), 5000, "the summary");
      const launch = () => allElements(byClass(root, "ns-confirm")).find((node) => node.localName === "button"
        && ["Launch", "Lanzar"].includes(node.textContent.trim()));
      const alerts = () => allElements(root).filter((node) => node.getAttribute?.("role") === "alert").map((node) => node.textContent);
      let before = null;
      if (failing === "launch") {
        await waitUntil(() => !launch().disabled, 5000, "a summary that can be launched");
        before = root.textContent;
        click(launch());
      }
      await waitUntil(() => alerts().length > 0, 5000, "the error");
      await pause();
      console.log(JSON.stringify({ before, after: root.textContent, alerts: alerts(),
        title: allElements(byClass(root, "ns-confirm-title")).find((node) => node.localName === "strong").textContent }));
      render(null, root);
    """.replace("__FAILING__", failing).replace("__LANG__", lang))
    if failing == "launch":
        assert [text for text in READY[lang] if text not in out["before"]] == []
        assert out["alerts"] == [START_REFUSED[lang]]          # OFA-T19: a sentence, and what the server said in closed details next to it
        assert f"{SERVER_REASON} (invalid_request)" in out["after"]
    else:
        assert all(SERVER_REASON in alert for alert in out["alerts"])
    assert [text for text in READY[lang] if text in out["after"]] == []
    assert out["title"] == "Write draft"                         # the readable name, not the workflow's id


@needs_node
def test_the_summary_is_not_ready_before_its_preview_is_read():
    """For an instant it said «ready» and the click did nothing: found by the whole suite on a busy machine."""
    out = run_folder_scene(REFUSE + r"""
      api.routes["GET /gui/api/workflows"] = () => reply([{ id: "write_draft", description: "Write a clear text" }]);
      api.routes["GET /gui/api/workflows/write_draft/inputs"] = () => reply({ id: "write_draft", description: "Write a clear text",
        inputs: [], steps: [] });
      api.routes["POST /gui/api/new-session/interpret"] = () => reply({ source: "keywords", reason: "no_model", proposal: null });
      const open = [], seen = [];
      const launch = () => allElements(byClass(root, "ns-confirm")).find((node) => node.localName === "button" && node.textContent.trim() === "Launch");
      const look = () => { if (byClass(root, "ns-confirm")) seen.push(launch().disabled); };
      // Looked at in the instant the preview is asked for, so what is seen does not depend on how busy the machine is.
      api.routes["POST /gui/api/runs/preview"] = () => { look(); return new Promise((resolve) => { open.push(() => resolve(okPreview())); }); };
      const root = await mount("en", "advanced");
      const send = () => byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });
      type(root, "Write a clear text");
      await pause();
      send();
      await waitUntil(() => Boolean(byClass(root, "ns-card-name")), 5000, "the workflow's card");
      let card = byClass(root, "ns-card-name");
      while (card && card.localName !== "button") card = card.parentNode;
      click(card || allElements(root).find((node) => node.localName === "button" && hasClass(node, "ns-card")));
      await waitUntil(() => Boolean(byClass(root, "ns-question")), 5000, "the project question");
      type(root, "Example");
      await pause();
      send();
      while (open.length === 0) { look(); await new Promise((resolve) => setImmediate(resolve)); }
      await pause(); look();
      open.splice(0).forEach((answer) => answer());
      await waitUntil(() => !launch().disabled, 5000, "a summary that can be launched");
      console.log(JSON.stringify({ early: seen.length > 1, enabled: seen.filter((disabled) => !disabled).length }));
      render(null, root);
    """)
    assert out == {"early": True, "enabled": 0}, out


@needs_node
def test_a_refused_single_session_never_says_that_it_is_ready():
    out = run_folder_scene(REFUSE + SINGLE_MODEL_SETUP + r"""
      api.routes["POST /gui/api/runs"] = refused;
      type(root, "Write a summary");
      await pause();
      byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });
      await waitUntil(() => Boolean(byClass(root, "ns-confirm")), 5000, "the summary");
      const before = root.textContent;
      click(buttonNamed(byClass(root, "ns-confirm"), "Launch"));
      const alerts = () => allElements(root).filter((node) => node.getAttribute?.("role") === "alert").map((node) => node.textContent);
      await waitUntil(() => alerts().length > 0, 5000, "the error");
      console.log(JSON.stringify({ before, after: root.textContent, alerts: alerts() }));
      render(null, root);
    """)
    assert READY["en"][2] in out["before"] and READY["en"][2] not in out["after"]
    assert out["alerts"] == [START_REFUSED["en"]] and f"{SERVER_REASON} (invalid_request)" in out["after"]
