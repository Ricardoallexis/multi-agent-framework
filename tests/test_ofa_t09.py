# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T09: a text-only office draft becomes a checked, reviewable package."""
from __future__ import annotations

import io
import json
import zipfile

import pytest
import yaml
from fastapi.testclient import TestClient

from multiagent.adapters.fake import FakeAdapter
from multiagent.adapters.base import LLMResponse
from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.contracts import OfficeDraftProposal
from multiagent.gui.token import ensure_token
from multiagent.run_request import RunRequest
from multiagent.services import ApplicationServices, ServiceError
from multiagent.services.new_session import _BudgetCut, _Refused, _SecretReview
from multiagent.errors import QuotaExceeded
from test_office_install_card import _decide


GOOD = {
    "name": "Café: {ideas} #1", "description": "Organiza pedidos: 'mañana'\nRevisión final.",
    "areas": [
        {"name": "Menú", "purpose": "Preparar: el menú # semanal", "asks": "¿Qué platos {prefieres}?",
         "delivers": "Un borrador 'listo'\npara revisar", "rules": ["No inventar precios: {precio}."],
         "sensitive": False},
        {"name": "Menú", "purpose": "Revisar los avisos", "asks": "¿Qué aviso?",
         "delivers": "Texto para revisar", "rules": [], "sensitive": True},
    ],
}


class Scripted(FakeAdapter):
    def __init__(self, answer=GOOD):
        super().__init__()
        self.answer = answer
        self.prompts = []

    def generate_structured(self, *, spec, prompt, output_schema, requires_web=False, effort=None):
        self.prompts.append(prompt)
        parsed = output_schema.model_validate(self.answer)
        return LLMResponse(parsed=parsed, raw_text=parsed.model_dump_json(), provider="fake", model="fixture",
                           tokens_in=10, tokens_out=20, latency_ms=1)


@pytest.fixture
def world(tmp_path):
    opened = []

    def start(*, adapter=None, model="local_default"):
        settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False,
                            mock_mode=True, bundle_scan="off", gui_new_session_model=model,
                            gui_token_file=tmp_path / "gui-token", gemini_api_key="",
                            openai_api_key="", openai_enabled=False,
                            gui_claude_home=tmp_path / "home-a", gui_codex_home=tmp_path / "home-b",
                            gui_copilot_home=tmp_path / "home-c", gui_antigravity_home=tmp_path / "home-d")
        made = ApplicationServices.create(settings, dry_run=True,
                                          adapter_overrides={"fake": adapter} if adapter else None)
        opened.append(made)
        return made

    yield start
    for made in opened:
        made.bundle_scans.close()
        made.runs.close()


def service(made):
    from multiagent.services.office_draft import OfficeDraftServices
    return OfficeDraftServices(made)


def test_stage_is_deterministic_and_checked_then_waits_for_approval(world):
    made = world()
    draft = service(made)
    first = draft.package_bytes(GOOD)
    assert first == draft.package_bytes(GOOD)
    with zipfile.ZipFile(io.BytesIO(first)) as archive:
        names = archive.namelist()
        assert len(names) == 1 + 2 * 5
        office = yaml.safe_load(archive.read("office.yaml"))
        assert office["orchestrator"]["enabled"] is True
        assert office["orchestrator"]["default_plan"] == [
            {"area": "menu", "workflow": "draft"}, {"area": "menu-2", "workflow": "draft"}]
        assert [item["id"] for item in office["areas"]] == ["menu", "menu-2"]
        assert office["areas"][1]["sensitivity"] == "sensitive"
        prompt = archive.read("areas/menu/prompts/menu/draft.v1.md").decode()
        assert "{{precio}}" in prompt and "{{prefieres}}" in prompt
        team = yaml.safe_load(archive.read("areas/menu/team.yaml"))
        assert [member["kind"] for member in team["members"]] == ["agent", "person"]
        assert all(role["permissions"] == [] for role in team["roles"])
        flow = yaml.safe_load(archive.read("areas/menu/workflows/draft.yaml"))
        assert flow["steps"][0]["checkpoint_after"] is True
        assert not flow["steps"][0].get("tools")
        contract = yaml.safe_load(archive.read("areas/menu/contracts.yaml"))
        assert contract["samples"]
    card = draft.stage(GOOD)
    assert card["level"] == "data" and card["office"]["id"] == "cafe-ideas-1"
    assert made.offices.list() == []
    with pytest.raises(ServiceError):
        made.offices.install_staged(card["stage_id"], approval_id=card["approval_id"])
    assert made.offices.list() == []
    rehearsal = made.office_rehearsal.run(card["stage_id"])
    assert rehearsal["state"] == "finished"
    assert rehearsal["flows"][0]["steps"][0]["state"] == "ran"
    _decide(made, card["approval_id"])
    installed = made.offices.install_staged(card["stage_id"], approval_id=card["approval_id"])
    assert installed["office"]["id"] == "cafe-ideas-1"
    assert made.offices.get("cafe-ideas-1")["areas"][1]["sensitivity"] == "sensitive"
    bundle = "cafe-ideas-1__menu"
    run = made.runs.create(RunRequest(project_name="Office draft check", workflow_id="draft",
                                      inputs={"request": "Prepare a draft for review"}), bundle=bundle)
    runtime = made.runs._bundle_runtime(bundle)
    assert runtime is not None and runtime.worker is not None
    assert runtime.worker.process_once()
    result = made.runs.get(run["id"])
    assert result["status"] == "waiting_human" and result["waiting_reason"] == "review"


def test_fixed_words_follow_the_language_and_a_route_name_is_never_an_office_id(world):
    draft = service(world())
    with zipfile.ZipFile(io.BytesIO(draft.package_bytes({**GOOD, "name": "Stage"}, language="es"))) as archive:
        office = yaml.safe_load(archive.read("office.yaml"))
        team = yaml.safe_load(archive.read("areas/menu/team.yaml"))
        flow = yaml.safe_load(archive.read("areas/menu/workflows/draft.yaml"))
    assert office["id"] == "stage-2"
    assert office["orchestrator"]["name"] == "Coordinación"
    assert [member["name"] for member in team["members"]] == ["IA que redacta", "Persona que revisa"]
    assert flow["inputs"][0]["label"] == "Encargo"
    assert draft.stage(GOOD, language="es")["level"] == "data"


def test_draft_uses_guarded_call_and_wraps_all_person_and_model_text(world):
    adapter = Scripted()
    made = world(adapter=adapter)
    draft = service(made)
    result = draft.draft("Build an office", previous=GOOD, correction="Change the menu")
    assert result["reason"] == "" and result["draft"] == GOOD
    assert made.offices.list() == []
    prompt = adapter.prompts[0]
    assert "OFFICE_REQUEST:" in prompt and "PREVIOUS_DRAFT_JSON:" in prompt and "CORRECTION:" in prompt
    assert sum(line.startswith("<<<UNTRUSTED_DATA ") for line in prompt.splitlines()) == 3


def test_correction_cannot_lower_a_sensitive_area(world):
    answer = json.loads(json.dumps(GOOD))
    answer["areas"][1]["sensitive"] = False
    made = world(adapter=Scripted(answer))
    result = service(made).draft("Office request", previous=GOOD, correction="Improve the text")
    assert result["reason"] == ""
    assert result["draft"]["areas"][1]["sensitive"] is True


def test_a_correction_keeps_the_private_areas_and_marks_no_other():
    from multiagent.services.office_draft import _keep_sensitive

    def areas(*items):
        return [{"name": name, "sensitive": sensitive} for name, sensitive in items]

    before = areas(("Menu", False), ("Clients", True), ("Notices", False))
    moved = areas(("Clients", False), ("Menu", False), ("Shopping", False), ("Notices", False))
    _keep_sensitive(before, moved)
    assert [area["sensitive"] for area in moved] == [True, False, False, False]
    renamed = areas(("Menu", False), ("Customers", False), ("Notices", False))
    _keep_sensitive(before, renamed)
    assert [area["sensitive"] for area in renamed] == [False, True, False]
    # Renamed and moved in the same correction: it cannot be told which one it is, so both new names stay private.
    shuffled = areas(("Ventas", False), ("Clientes nuevos", False), ("Turnos", False))
    _keep_sensitive(areas(("Clientes", True), ("Ventas", False)), shuffled)
    assert [area["sensitive"] for area in shuffled] == [False, True, True]


def test_non_latin_names_and_occupied_office_ids(world):
    made = world()
    draft = service(made)
    proposal = json.loads(json.dumps(GOOD))
    proposal["name"] = "Café"
    proposal["areas"][0]["name"] = "采购"
    proposal["areas"][1]["name"] = "采购"
    card = draft.stage(proposal)
    assert card["office"]["id"] == "cafe"
    assert [area["id"] for area in card["areas"]] == ["area-1", "area-2"]
    made.office_rehearsal.run(card["stage_id"])
    _decide(made, card["approval_id"])
    made.offices.install_staged(card["stage_id"], approval_id=card["approval_id"])
    assert draft.stage(proposal)["office"]["id"] == "cafe-2"


@pytest.mark.parametrize("extra", [{"permissions": []}, {"path": "x"}])
def test_extra_model_fields_are_rejected(world, extra):
    made = world()
    invalid = json.loads(json.dumps(GOOD))
    invalid["areas"][0].update(extra)
    with pytest.raises(ServiceError) as caught:
        service(made).stage(invalid)
    assert caught.value.code == "invalid_request"


def test_contract_limits_each_rule():
    proposal = json.loads(json.dumps(GOOD))
    proposal["areas"][0]["rules"] = ["x" * 401]
    with pytest.raises(ValueError):
        OfficeDraftProposal.model_validate(proposal)


def test_routes_draft_and_stage_without_installing(world):
    made = world(adapter=Scripted())
    token = ensure_token(made.settings.gui_token_file)
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(services=made), base_url="http://localhost") as client:
        response = client.post("/gui/api/offices/draft", headers=headers, json={"text": "Build an office"})
        assert response.status_code == 200, response.text
        assert response.json()["draft"] == GOOD
        staged = client.post("/gui/api/offices/draft/stage", headers=headers, json={"draft": GOOD})
        assert staged.status_code == 200, staged.text
        assert staged.json()["office"]["id"] == "cafe-ideas-1"
    assert made.offices.list() == []


@pytest.mark.parametrize("reason,error", [
    ("secret_review_required", _SecretReview("approval-test")),
    ("budget_cut", _BudgetCut()),
    ("budget_unknown_cost", _BudgetCut("cost", "budget_unknown_cost")),
    ("refused", _Refused()),
    ("limit_reached", QuotaExceeded("quota")),
])
def test_guard_reasons(world, monkeypatch, reason, error):
    made = world()
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(made.new_session, "_ask", fail)
    assert service(made).draft("Office request")["reason"] == reason


def test_cloud_confirmation_and_invalid_output(world, monkeypatch):
    made = world(model="cloud_fast")
    draft = service(made)
    assert draft.draft("Office request")["reason"] == "cloud_confirmation_required"
    monkeypatch.setattr(made.new_session, "_ask", lambda *args, **kwargs: {"name": "Bad", "areas": []})
    assert draft.draft("Office request", confirm_cloud=True)["reason"] == "invalid_output"
