"""The recipe GUI is a human only surface."""

import json
import subprocess
from pathlib import Path

import pytest

from tests.test_gui11_add_agent import NODE, node, needs_node
from tests.test_gui3_context_panel import _shell_dom_prelude

from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.executors import recipe
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices


ROOT = Path(__file__).resolve().parents[1]
APPS = ROOT / "multiagent/gui/static/extensions/apps"


def test_recipe_section_is_advanced_only():
    source = (APPS / "recipe.js").read_text(encoding="utf-8")
    assert 'mode !== "simple" && html`<h3>' in source
    assert "apiGet(PATH, token)" in source and "recipeBox(row)" in source
    index = (APPS / "index.js").read_text(encoding="utf-8")
    assert "RecipeSection" in index


@needs_node
def test_recipe_box_is_one_task_way_with_no_isolation_claim():
    out = node(f"""
      const recipe = await import({(APPS / 'recipe-model.js').as_uri()!r});
      console.log(JSON.stringify(recipe.recipeBox({{ id: 'recipe_example', name: 'Example', state: 'active' }})));
    """)
    assert [way["kind"] for way in out["ways"]] == ["tasks"]
    assert "personal connectors" not in out["ways"][0]["why"]
    source = (APPS / "recipe.js").read_text(encoding="utf-8")
    assert "<${AgentBox} box=${box}" in source
    assert 'mode !== "simple" && html`' in source
    assert 'mode !== "simple" && html`<button type="button" class="btn secondary"' in source


def test_a_recipe_that_is_not_finished_says_in_simple_mode_where_to_finish_it():
    source = (APPS / "recipe.js").read_text(encoding="utf-8")
    line = 'mode === "simple" && !row.valid && html`<p class="apps-notice" role="status">${t("ext.apps.recipe.finish_in_advanced")}</p>`'
    assert line in source and source.index(line) < source.index('row.valid && row.state !== "active"')
    texts = (APPS / "i18n.js").read_text(encoding="utf-8")
    assert "Turn on advanced mode in Settings to finish it." in texts and "Activa el modo avanzado en Ajustes para terminarla." in texts


def test_every_gate_reason_and_advisory_warning_are_translated_twice():
    source = (APPS / "i18n.js").read_text(encoding="utf-8")
    for reason in recipe.REASONS:
        assert source.count('"ext.apps.recipe.reason.' + reason + '"') == 2
    assert source.count('"ext.apps.recipe.review_warning"') == 2
    model = (APPS / "recipe-model.js").read_text(encoding="utf-8")
    assert "may_skip_confirmations" in model


# The real card in Node with a fake DOM: the help is read, then «Draft with AI» gets the answers of the server in order.
DRAFT_SCENE = r"""
  const { render, html } = await import(__PREACT__);
  const { setLanguage } = await import(__I18N__);
  const { setCurrentMode } = await import(__MODE__);
  const { RecipeSection } = await import(__RECIPE__);
  setLanguage(__LANG__); setCurrentMode("advanced");
  const ANSWERS = __ANSWERS__;
  const sent = [];
  const row = { id: "recipe_example", name: "Example", state: "disabled", valid: false, program: "C:/tools/example.exe", argv: ["run"] };
  globalThis.fetch = async (path, options = {}) => {
    const reply = (body) => ({ ok: true, status: 200, json: async () => body });
    if (String(path).endsWith("/help")) return reply({ bytes: 10, flags: ["--model"], levels_by_flag: {} });
    if (String(path).endsWith("/draft")) { sent.push(JSON.parse(options.body)); return reply(ANSWERS.shift()); }
    return reply({ recipes: [row] });
  };
  const root = document.createElement("div");
  document.body.appendChild(root);
  render(html`<${RecipeSection} mode="advanced" token="fake" />`, root);
  const all = () => allElements(root);
  const button = (id) => all().find((node) => node.localName === "button" && hasClass(node, "btn") && node.textContent.trim() === id);
  const press = async (id) => {
    await waitUntil(() => button(id) && !button(id).disabled, 3000, id);
    button(id).emit("click", { target: button(id) });
    await new Promise((resolve) => setTimeout(resolve, 60));
  };
  const alertText = () => all().filter((node) => node.getAttribute?.("role") === "alert").map((node) => node.textContent.trim());
  const cloudBox = () => all().find((node) => node.localName === "input" && node.getAttribute("type") === "checkbox");
  const seen = () => ({ alert: alertText(), box: cloudBox() ? cloudBox().parentNode.textContent.trim() : null, ticked: cloudBox() ? cloudBox().checked : null });
  await press(__HELP__);
  const steps = [];
  const total = ANSWERS.length;
  for (let index = 0; index < total; index += 1) {
    await press(__DRAFT__);
    steps.push(seen());
    const box = cloudBox();
    if (box && !box.checked) { box.checked = true; box.emit("change", { target: box }); await new Promise((resolve) => setTimeout(resolve, 30)); }
  }
  console.log(JSON.stringify({ steps, sent: sent.map((body) => [body.confirm_cloud, body.cloud_model]) }));
  render(null, root);
"""


def draft_steps(language: str, answers: list, help_button: str, draft_button: str) -> dict:
    static = APPS.parents[1]
    script = DRAFT_SCENE
    for name, path in {"__PREACT__": "vendor/htm-preact-standalone.module.js", "__I18N__": "js/i18n.js", "__MODE__": "js/gui-mode.js",
                       "__RECIPE__": "extensions/apps/recipe.js"}.items():
        script = script.replace(name, json.dumps((static / path).as_uri()))
    for name, value in {"__LANG__": language, "__ANSWERS__": answers, "__HELP__": help_button, "__DRAFT__": draft_button}.items():
        script = script.replace(name, json.dumps(value))
    run = subprocess.run([NODE, "--input-type=module", "-e", _shell_dom_prelude() + script], capture_output=True, text=True,
                         encoding="utf-8", timeout=60, cwd=static)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@needs_node
@pytest.mark.parametrize("language, help_button, draft_button, confirm, asks, failed", [
    ("en", "Read help", "Draft with AI", "Send the help to {} (cloud) after secret review", "Confirm cloud use for this model.",
     "The model could not draft this recipe."),
    ("es", "Leer ayuda", "Borrador con IA", "Enviar la ayuda a {} (nube) tras revisar secretos",
     "Confirma el uso de la nube para este modelo.", "El modelo no pudo redactar esta receta."),
])
def test_the_cloud_question_names_the_model_and_the_failure_is_said_in_words(language, help_button, draft_button, confirm, asks, failed):
    """UX-T46 (M18): the box says which cloud model gets the help, the alert says why nothing was drafted, and a yes is for that model."""
    out = draft_steps(language, [
        {"reason": "cloud_confirmation_required", "draft": None, "model": "first-cloud-model"},
        {"reason": "cloud_confirmation_required", "draft": None, "model": "second-cloud-model"},      # another model is in use by now
        {"reason": "model_error", "draft": None, "model": "second-cloud-model"},
    ], help_button, draft_button)
    assert out["steps"][0] == {"alert": [asks], "box": confirm.format("first-cloud-model"), "ticked": False}
    assert out["steps"][1] == {"alert": [asks], "box": confirm.format("second-cloud-model"), "ticked": False}
    assert out["steps"][2] == {"alert": [failed], "box": confirm.format("second-cloud-model"), "ticked": True}
    assert out["sent"] == [[False, None], [True, "first-cloud-model"], [True, "second-cloud-model"]]


@needs_node
def test_a_draft_that_a_budget_stopped_says_why_and_how_to_go_on():
    out = node(f"""
      const recipe = await import({(APPS / 'recipe-model.js').as_uri()!r});
      console.log(JSON.stringify(["budget_cut", "budget_unknown_cost", "disabled"].map(recipe.reasonText)));
    """)
    assert len(set(out)) == 3 and not any("ext.apps" in text or "common.error" in text for text in out)
    assert "raise the amount" in out[0] and "A higher amount does not help" in out[1]


def test_browser_routes_reject_program_in_put_and_cancel_pick(tmp_path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    app = create_app(services=services)
    app.state.file_picker = lambda **kwargs: None
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app, base_url="http://localhost") as client:
        made = client.post("/gui/api/cli-recipes", headers=headers, json={"name": "Example CLI"})
        assert made.status_code == 200, made.text
        identifier = made.json()["id"]
        forbidden = client.put(f"/gui/api/cli-recipes/{identifier}", headers=headers,
                               json={"program": "C:/elsewhere/examplecli.exe"})
        assert forbidden.status_code == 422
        cancelled = client.post(f"/gui/api/cli-recipes/{identifier}/program/pick", headers=headers, json={})
        assert cancelled.status_code == 200 and cancelled.json()["cancelled"]
        assert "program" not in services.cli_recipes.get(identifier)
    services.runs.close()
