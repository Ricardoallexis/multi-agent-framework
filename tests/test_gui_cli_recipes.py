"""The recipe GUI is a human only surface."""

from pathlib import Path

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
    assert "mode !== \"advanced\"" in source
    index = (APPS / "index.js").read_text(encoding="utf-8")
    assert "RecipeSection" in index


def test_every_gate_reason_and_advisory_warning_are_translated_twice():
    source = (APPS / "i18n.js").read_text(encoding="utf-8")
    for reason in recipe.REASONS:
        assert source.count('"ext.apps.recipe.reason.' + reason + '"') == 2
    assert source.count('"ext.apps.recipe.review_warning"') == 2
    model = (APPS / "recipe-model.js").read_text(encoding="utf-8")
    assert "may_skip_confirmations" in model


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
