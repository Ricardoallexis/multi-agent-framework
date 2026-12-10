"""The model may only propose recipe fields."""

from pydantic import ValidationError
import pytest
from pathlib import Path
from types import SimpleNamespace

from multiagent.contracts import CliRecipeProposal, ModelTier
from multiagent.services.cli_recipes import CliRecipeServices


def test_draft_schema_rejects_program_and_identity():
    valid = dict(argv=["run"], prompt="stdin", permission_args={"read": [], "write": []},
                 success={"exit_codes": [0]}, output={"format": "text"}, usage=None)
    assert CliRecipeProposal.model_validate(valid).argv == ["run"]
    for forbidden in ("program", "id", "name", "models", "efforts", "help_sha256"):
        with pytest.raises(ValidationError):
            CliRecipeProposal.model_validate({**valid, forbidden: "forbidden"})


def fake_service(monkeypatch, answer, *, tier=ModelTier.LOCAL, help_text="run --yolo"):
    calls = []
    owner = SimpleNamespace(enabled=True, _model_tier=lambda: tier)
    owner._ask = lambda prompt, **kwargs: (calls.append((prompt, kwargs)) or answer)
    settings = SimpleNamespace(gui_new_session_model="example-model")
    service = CliRecipeServices(SimpleNamespace(new_session=owner, settings=settings))
    monkeypatch.setattr(service, "_cached_help", lambda identifier: help_text)
    monkeypatch.setattr(service, "get", lambda identifier: {
        "name": "Example CLI", "program": str(Path.home() / "tools" / "examplecli.exe")})
    return service, calls


def test_draft_rejects_bypass_and_extra_program(monkeypatch):
    answer = {"argv": ["run", "--yolo"], "prompt": "stdin",
              "permission_args": {"read": [], "write": []}}
    service, calls = fake_service(monkeypatch, answer)
    refused = service.draft("recipe_example")
    assert refused["reason"] == "invalid_output"
    assert refused["reasons"] == ["flag_bypasses_permissions"]
    assert len(calls) == 1
    service, _ = fake_service(monkeypatch, {**answer, "program": "forbidden"})
    assert service.draft("recipe_example")["reason"] == "invalid_output"


def test_cloud_confirmation_is_bound_and_home_is_masked(monkeypatch):
    home = str(Path.home())
    answer = {"argv": ["run"], "prompt": "stdin", "permission_args": {"read": [], "write": []}}
    service, calls = fake_service(monkeypatch, answer, tier=ModelTier.CLOUD,
                                  help_text="run " + home)
    held = service.draft("recipe_example")
    assert held["reason"] == "cloud_confirmation_required" and not calls
    held = service.draft("recipe_example", confirm_cloud=True, cloud_model="another-model")
    assert held["reason"] == "cloud_confirmation_required" and not calls
    done = service.draft("recipe_example", confirm_cloud=True, cloud_model="example-model")
    assert done["reason"] == ""
    assert "<HOME>" in calls[0][0] and home not in calls[0][0]
