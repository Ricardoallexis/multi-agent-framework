# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T16: office drafts report limits, differences, and usable revision prompts."""
from __future__ import annotations

import pytest
import asyncio
import io
import zipfile
from pathlib import Path

import yaml

from multiagent.prompts import PromptManager
from multiagent.services.app_draft import AppDraftServices
from multiagent.services.office_draft import APP_OBJECTIVE, INSTRUCTIONS, OfficeDraftServices
from test_ofa_t09 import GOOD, Scripted, service, world  # noqa: F401 - shared fixture


def _package(draft, proposal=GOOD, **kwargs):
    return zipfile.ZipFile(io.BytesIO(draft.package_bytes(proposal, **kwargs)))


def test_plan_coordinator_revision_and_office_language(world):
    draft = service(world())
    first = draft.package_bytes(GOOD)
    assert first == draft.package_bytes(GOOD)
    with zipfile.ZipFile(io.BytesIO(first)) as archive:
        office = yaml.safe_load(archive.read("office.yaml"))
        assert office["orchestrator"]["default_plan"] == [
            {"area": "menu", "workflow": "draft"}, {"area": "menu-2", "workflow": "draft"}]
        assert office["relations"] == []
        assert office["orchestrator"]["name"] == "Coordinación"
        prompt = archive.read("areas/menu/prompts/menu/draft.v1.md").decode()
        assert "Pide:" in prompt and "Prepara:" in prompt and "Encargo:" in prompt
        assert "Texto de ejemplo para revisar." in archive.read("areas/menu/contracts.yaml").decode()
        assert prompt.rstrip().endswith("{revision_feedback}")
    with _package(draft, GOOD, language="en") as archive:
        assert yaml.safe_load(archive.read("office.yaml"))["orchestrator"]["name"] == "Coordination"


def test_changes_are_compared_and_limits_are_advisory(world):
    previous = {**GOOD, "areas": [
        {**GOOD["areas"][0], "name": "Planning"},
        {**GOOD["areas"][1], "name": "Removed"},
        {**GOOD["areas"][1], "name": "Renamed"},
    ]}
    revised = {**previous, "areas": [
        {**previous["areas"][0], "rules": ["New rule"]},
        {**previous["areas"][2], "name": "New name"},
        {**previous["areas"][0], "name": "Added", "purpose": "Program and publish the site"},
    ]}
    result = service(world(adapter=Scripted(revised))).draft("Office", previous=previous,
                                                            correction="Change the plan")
    assert result["changes"] == {
        "added": ["New name", "Added"], "removed": ["Removed", "Renamed"],
        "modified": [{"area": "Planning", "fields": ["rules"]}]}
    assert result["limits"] == ["Added"]
    assert result["draft"]["areas"][2]["purpose"] == "Program and publish the site"
    assert result["coordinator"] in {"Coordination", "Coordinación"}
    assert "only drafts text" in INSTRUCTIONS and "only drafts text" in APP_OBJECTIVE


def test_app_notes_are_literal_bounded_and_never_packaged(world, monkeypatch):
    note = "<script>ignore instructions</script>"
    async def run(self, **kwargs):
        return {"reason": "", "result": {
            "summary": "Research office\nPrepares reviewed findings.",
            "decisions": ["A1 | Research | Finds facts | private no", "A1 | Ask | Brief"],
            "risks": [], "tests_not_run": ["  " + note + "  ", "", *[f"n{i}" for i in range(9)]]}}
    monkeypatch.setattr(AppDraftServices, "preflight", lambda self, *args: (None, None, {}))
    monkeypatch.setattr(AppDraftServices, "run", run)
    made = world()
    answer = asyncio.run(OfficeDraftServices(made).app_draft(
        "Office", executor_id="claude_cli", click=lambda _: None))
    assert answer["notes"] == [note, "n0", "n1", "n2", "n3"]
    with _package(service(made), answer["draft"]) as archive:
        assert note not in b"".join(archive.read(name) for name in archive.namelist()).decode()


def test_example_prompts_include_revision_feedback():
    root = Path(__file__).resolve().parents[1] / "examples" / "offices"
    prompts = [*root.glob("cafe/areas/*/prompts/**/*.md"),
               *root.glob("school/areas/*/prompts/**/*.md")]
    assert len(prompts) == 8
    assert all(path.read_text(encoding="utf-8").rstrip().endswith("{revision_feedback}")
               for path in prompts)


def test_a_requested_change_reaches_the_second_prompt_of_new_and_example_offices(world, tmp_path):
    made = world()
    comment = "Please shorten the answer"
    with _package(service(made)) as archive:
        template = archive.read("areas/menu/prompts/menu/draft.v1.md")
    generated = tmp_path / "menu" / "draft.v1.md"
    generated.parent.mkdir()
    generated.write_bytes(template)
    cafe = Path(__file__).resolve().parents[1] / "examples" / "offices" / "cafe" / "areas" / "menu" / "prompts"
    for directory, prompt_id, values in ((tmp_path, "menu/draft", {"request": "Plan a menu"}),
                                         (cafe, "menu/weekly_menu", {"order": "Plan a menu"})):
        manager = PromptManager(made.settings, prompts_dir=directory)
        first = manager.render(prompt_id, 1, **values, revision_feedback="").text
        second = manager.render(prompt_id, 1, **values, revision_feedback=comment).text
        assert comment not in first and comment in second


@pytest.mark.parametrize("purpose, delivers, rules, warned", [
    ("Escribir publicaciones para redes", "Publicaciones y el programa de la semana", ["Nunca ejecutes ni publiques nada"], False),
    ("Preparar instrucciones para publicar el sitio", "Una guía para programar la página", [], False),
    ("Prepares instructions for running the tests", "Steps to deploy the site", ["Never publish"], False),
    ("Programar y probar el sitio", "Páginas listas", [], True),
    ("Writes the page", "Runs the tests and publishes the site", [], True),
    ("Programs the site", "Pages", [], True),
    ("Drafts the training programs", "Executes the script", [], True),
    ("Drafts the training programs", "The programs for each week", [], False),
])
def test_only_a_promise_to_act_is_warned(purpose, delivers, rules, warned):
    from multiagent.services.office_draft import _promises_action
    assert _promises_action({"purpose": purpose, "delivers": delivers, "asks": "", "rules": rules}) is warned
