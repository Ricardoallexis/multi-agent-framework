"""SEC-T21: change guidance is checked before an app receives it."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices


BUNDLE = Path(__file__).parent / "fixtures" / "bundles" / "spec_review"
CONTENT = {"title": "Test title", "hook": "Test hook", "body": "Synthetic content long enough for the review step.",
           "cta": "Read more", "hashtags": ["#test"], "source_urls_used": []}


@pytest.fixture
def world(tmp_path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        max_llm_calls=4, gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings, bundles={"team": BUNDLE}, dry_run=True)
    headers = {"Authorization": f"Bearer {ensure_token(settings.gui_token_file)}"}
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        yield SimpleNamespace(client=client, services=services, headers=headers)
    services.runs.close()


def review(world, provider):
    response = world.client.post("/gui/api/runs", headers=world.headers,
                                 json={"workflow_id": "social_post", "project_name": "Synthetic",
                                       "inputs": {"topic": "Cats", "platform": "Instagram", "audience": "Readers",
                                                  "instructions": "Friendly"}, "execution_mode": "human_guided"})
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    assert world.services.system.worker.process_once()
    submitted = world.client.post(f"/gui/api/runs/{run_id}/human-submit", headers=world.headers,
                                  json={"raw_response": json.dumps(CONTENT), "provider": provider})
    assert submitted.status_code == 200, submitted.text
    return run_id


@pytest.mark.parametrize("provider", ["app:codex_cli", "app:claude_cli", "app:copilot_cli", "app:antigravity_cli"])
def test_app_change_with_secret_is_refused_without_saving_then_corrected(world, provider):
    run_id = review(world, provider)
    before = world.services.runs.get(run_id)
    rejected = world.client.post(f"/gui/api/runs/{run_id}/changes", headers=world.headers,
                                 json={"feedback": "password: Zorro2026Azul"})
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["details"]["reason"] == "secret_in_change"
    after = world.services.runs.get(run_id)
    assert after["status"] == before["status"] and after["events"] == before["events"]
    accepted = world.client.post(f"/gui/api/runs/{run_id}/changes", headers=world.headers,
                                 json={"feedback": "Make the ending shorter."})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["history"][-1]["feedback"] == "Make the ending shorter."


def test_person_written_step_keeps_its_existing_change_flow(world):
    run_id = review(world, "ChatGPT")
    response = world.client.post(f"/gui/api/runs/{run_id}/changes", headers=world.headers,
                                 json={"feedback": "password: Zorro2026Azul"})
    assert response.status_code == 200, response.text


def test_secret_in_a_comment_is_refused_before_saving(world):
    run_id = review(world, "app:codex_cli")
    before = world.services.runs.get(run_id)
    response = world.client.post(f"/gui/api/runs/{run_id}/changes", headers=world.headers,
                                 json={"feedback": "Make it shorter", "comments": [
                                     {"target": "body", "kind": "fix", "text": "password: Zorro2026Azul"}]})
    assert response.status_code == 422
    assert world.services.runs.get(run_id)["events"] == before["events"]


@pytest.mark.parametrize("language,notice", [
    ("es", "Tu cambio parece llevar una contraseña o una clave"),
    ("en", "Your change looks like it contains a password or key"),
])
def test_rejected_change_stays_in_the_box_until_corrected(language, notice):
    from test_ofa_t19a import WORKING, page

    out = page(r"""
      await show(); server.deliver("Test title", "Synthetic content long enough for review.");
      await has(__REVIEW__); await write("password: Zorro2026Azul");
      const original = globalThis.fetch; let refuse = true;
      globalThis.fetch = (path, options) => {
        if (String(path).includes("/changes") && refuse) return Promise.resolve({ok: false, status: 422,
          json: async () => ({detail: {code: "invalid_request", message: "raw server text",
            details: {reason: "secret_in_change"}}})});
        return original(path, options);
      };
      enter(); await has(__NOTICE__); await settle(80);
      const refused = {box: box().value, saved: server.changes.length, message: read()};
      await write("Shorter ending, please."); refuse = false; enter();
      await waitUntil(() => server.changes.length === 1, 4000, "corrected change");
      done({refused, saved: server.changes});
    """.replace("__NOTICE__", json.dumps(notice))
       .replace("__REVIEW__", json.dumps("Usar este texto" if language == "es" else "Use this text")),
               language=language, server={"app": WORKING})
    assert out["refused"]["box"] == "password: Zorro2026Azul"
    assert out["refused"]["saved"] == 0 and notice in out["refused"]["message"]
    assert out["saved"] == ["Shorter ending, please."]
