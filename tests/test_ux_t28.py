# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T28: the person chooses, in «Apps and models», the model that prepares drafts, and every request reads it once.

The services run with real routing over two recording adapters, one local (``ollama``) and one remote (``gemini``); no test
reaches a model or the network. The block of the page runs in Node over the page double of UX-T23, and one test measures it in
Edge at 390 px (MAF_EDGE=1)."""
from __future__ import annotations

import functools
import http.server
import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from edge_gate import EDGE, EDGE_CLOSE_JS, STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.adapters.base import LLMResponse
from multiagent.adapters.fake import FakeAdapter
from multiagent.config import Settings
from multiagent.contracts import ModelTier
from multiagent.api import create_app
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from multiagent.services.cli_recipes import CliRecipeServices
from multiagent.services.errors import ServiceError
from multiagent.services.gui_settings import GUI_SETTINGS_FILE, draft_model_in_use, load_file
from multiagent.services.office_draft import OfficeDraftServices
from multiagent.services.project_draft import ProjectDraftServices
from tests.test_ux_t23 import NODE, PAGE, needs_node, run_node

ROUTE = "/gui/api/settings/draft-model"
LOCAL, REMOTE, OTHER_REMOTE = "local_default", "cloud_fast", "openai_optional"
APPS = STATIC_DIR / "extensions" / "apps"
OFFICES, JS = STATIC_DIR / "extensions" / "offices", STATIC_DIR / "js"
OFFICE = {"name": "Corner bakery", "description": "Bread and notices.", "areas": [
    {"name": "Menu", "purpose": "Prepare the weekly menu", "asks": "Which dishes?", "delivers": "A draft to review",
     "rules": [], "sensitive": False}]}
ANSWERS = {
    "NewSessionProposal": {"workflow_id": "", "bundle": None, "inputs": {}, "project_name": "", "reason": "", "needs_plan": True},
    "OfficeDraftProposal": OFFICE,
    "OfficeExportProposal": {"summary": "One office.", "keep": [], "omit": [], "questions": []},
}


class Recorder(FakeAdapter):
    """An adapter that writes down each call; ``during`` runs inside the call, as another tab of the person could."""

    def __init__(self, name: str, calls: list[str]):
        super().__init__()
        self.name, self.calls, self.during = name, calls, None

    def generate_structured(self, *, spec, prompt, output_schema, requires_web=False, effort=None):
        self.calls.append(self.name)
        if self.during is not None:
            self.during()
        answer = ANSWERS.get(output_schema.__name__)
        if answer is None:
            raise RuntimeError("this test needs no answer here")
        parsed = output_schema.model_validate(answer)
        return LLMResponse(parsed=parsed, raw_text=parsed.model_dump_json(), provider=self.name, model="fixture",
                           tokens_in=1, tokens_out=1, latency_ms=1)


def make_services(tmp_path, **changes):
    settings = Settings(_env_file=None, **{**dict(
        local_dir=tmp_path / "local", worker_enabled=False, mock_mode=False, bundle_scan="off",
        gui_token_file=tmp_path / "gui-token", gui_new_session_model=LOCAL, egress_default="off",
        gemini_api_key="example-key", openai_api_key="", openai_enabled=False,
        gui_claude_home=tmp_path / "a", gui_codex_home=tmp_path / "b", gui_copilot_home=tmp_path / "c",
        gui_antigravity_home=tmp_path / "d"), **changes})
    calls: list[str] = []
    adapters = {name: Recorder(name, calls) for name in ("ollama", "gemini")}
    services = ApplicationServices.create(settings, dry_run=False, adapter_overrides=adapters)
    return SimpleNamespace(services=services, settings=settings, calls=calls, adapters=adapters,
                           choose=services.gui_settings.set_draft_model, view=services.gui_settings.draft_model_view)


@pytest.fixture
def world(tmp_path, monkeypatch):
    opened = []

    def start(**changes):
        made = make_services(tmp_path, **changes)
        opened.append(made.services)
        monkeypatch.setattr(made.services.cli_recipes, "_cached_help", lambda identifier: "usage: example run")
        monkeypatch.setattr(made.services.cli_recipes, "get", lambda identifier: {
            "name": "Example", "program": str(Path.home() / "tools" / "example.exe")})
        # An installed office with no private area and cloud use allowed; the tests of a private one say so.
        monkeypatch.setattr(made.services.offices, "privacy", lambda office_id: {
            "local_only": False, "areas": [{"id": "menu", "data_class": "non_sensitive", "cloud_effective": True}]})
        monkeypatch.setattr(made.services.office_package_chat, "_protected", lambda material: (False, True))
        monkeypatch.setattr(made.services.projects, "get", lambda project_id: {
            "title": "Shop", "name": "shop", "visibility": "private", "stages": []})
        return made

    yield start
    for services in opened:
        services.bundle_scans.close()
        services.runs.close()


def install_office(services) -> str:
    drafts = OfficeDraftServices(services)
    staged = drafts.stage(OFFICE)
    services.user_approvals.decide(staged["approval_id"], "approve")
    services.offices.install_staged(staged["stage_id"], approval_id=staged["approval_id"])
    return staged["office"]["id"]


def planner(services, confirm):
    return services.planning.propose("model", {"group_id": "launch", "goal": "Launch a product"}, confirm_cloud=confirm)


USES = {
    "new_chat": lambda s, confirm: s.new_session.interpret("Write a post", confirm_cloud=confirm),
    "plan": lambda s, confirm: s.new_session.draft_plan("Write a post", confirm_cloud=confirm),
    "planner": planner,
    "project": lambda s, confirm: ProjectDraftServices(s).draft("Open a shop", confirm_cloud=confirm),
    "stage": lambda s, confirm: ProjectDraftServices(s).draft_stage("shop", "Add a stage", expected_revision=1, confirm_cloud=confirm),
    "office": lambda s, confirm: OfficeDraftServices(s).draft("A bakery", confirm_cloud=confirm),
    "export": lambda s, confirm: s.office_package_chat.draft(install_office(s), "Share it", confirm_cloud=confirm),
    "import": lambda s, confirm: s.office_package_chat.explain(OfficeDraftServices(s).stage(OFFICE)["stage_id"],
                                                               confirm_cloud=confirm),
    "recipe": lambda s, confirm: s.cli_recipes.draft("recipe_example", confirm_cloud=confirm),
}


def ask(services, use: str, confirm: bool = False):
    """The answer, or the refusal of the uses that raise it (this test's adapter gives no plan)."""
    try:
        return USES[use](services, confirm)
    except ServiceError as refused:
        return {"reason": "refused_with_error", "message": str(refused)}


# --- one choice for every use ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("use", sorted(USES))
def test_a_choice_changes_every_use_at_once_and_clearing_it_goes_back(world, use):
    made = world()
    ask(made.services, use, confirm=True)
    assert set(made.calls) == {"ollama"}
    made.calls.clear()
    made.choose(REMOTE)
    ask(made.services, use, confirm=True)
    assert set(made.calls) == {"gemini"}
    made.calls.clear()
    made.choose(None)
    ask(made.services, use, confirm=True)
    assert set(made.calls) == {"ollama"}


@pytest.mark.parametrize("use", sorted(USES))
def test_a_chosen_remote_model_still_asks_and_the_question_names_it(world, use):
    made = world()
    made.choose(REMOTE)
    for _ in range(2):                          # every chat asks: the choice is never a yes
        answer = ask(made.services, use)
        assert made.calls == []
        if use == "planner":
            assert REMOTE in answer["message"] and "confirm_cloud" in answer["message"]
        else:
            assert answer["reason"] == "cloud_confirmation_required"
            assert answer["model"] == REMOTE and answer["tier"] == "cloud"


# --- one reading for the tier and the call ----------------------------------------------------------------------------------

@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("use", sorted(set(USES) - {"planner"}))
def test_a_change_between_the_level_and_the_call_sends_nothing_to_the_cloud(world, monkeypatch, use, confirm):
    made = world()
    owner = made.services.new_session
    real, turns = owner._model_tier, []

    def level(*args):
        tier = real(*args)
        turns.append(tier)
        made.choose(REMOTE)                     # another tab changes the model right after the level was read
        return tier

    monkeypatch.setattr(owner, "_model_tier", level)
    ask(made.services, use, confirm)
    assert set(turns) == {ModelTier.LOCAL}
    assert set(made.calls) == {"ollama"}
    assert draft_model_in_use(made.services) == REMOTE      # the change holds from the next request on


@pytest.mark.parametrize("confirm", [False, True])
def test_the_planner_uses_the_model_whose_level_it_read(world, monkeypatch, confirm):
    from multiagent.planning import model as planning_model
    made = world()
    real = planning_model.build_call_guards
    monkeypatch.setattr(planning_model, "build_call_guards", lambda environment: (made.choose(REMOTE), real(environment))[1])
    ask(made.services, "planner", confirm)
    assert made.calls == ["ollama"]


def test_a_change_during_the_first_call_does_not_reach_the_plan_of_the_same_request(world):
    made = world()
    made.adapters["ollama"].during = lambda: made.choose(REMOTE)
    ask(made.services, "new_chat", confirm=True)
    assert len(made.calls) >= 2 and set(made.calls) == {"ollama"}      # the proposal, then its plan
    made.calls.clear()
    assert ask(made.services, "new_chat")["model"] == REMOTE and made.calls == []


def test_a_request_of_another_thread_does_not_inherit_the_model_of_this_one(world):
    made = world()
    seen = []

    def other():
        made.choose(REMOTE)
        thread = threading.Thread(target=lambda: seen.append(ask(made.services, "office")["model"]))
        thread.start()
        thread.join(30)

    made.adapters["ollama"].during = other
    assert ask(made.services, "office")["model"] == LOCAL
    assert seen == [REMOTE] and made.calls == ["ollama"]


def test_a_change_from_remote_to_local_keeps_the_answer_true(world):
    made = world()
    made.choose(REMOTE)
    made.adapters["gemini"].during = lambda: made.choose(LOCAL)
    answer = ask(made.services, "office", confirm=True)
    assert (answer["model"], answer["tier"]) == (REMOTE, "cloud") and made.calls == ["gemini"]


@pytest.mark.parametrize("use", ["office", "project", "recipe", "new_chat", "plan", "export", "import"])
def test_a_yes_for_one_remote_model_is_not_a_yes_for_the_one_chosen_later(world, use):
    made = world(openai_api_key="example-key", openai_enabled=True, openai_model="example-model")
    made.choose(OTHER_REMOTE)
    calls = {
        "office": lambda: OfficeDraftServices(made.services).draft("A bakery", confirm_cloud=True, cloud_model=REMOTE),
        "project": lambda: ProjectDraftServices(made.services).draft("A shop", confirm_cloud=True, cloud_model=REMOTE),
        "recipe": lambda: made.services.cli_recipes.draft("recipe_example", confirm_cloud=True, cloud_model=REMOTE),
        "new_chat": lambda: made.services.new_session.interpret("Write a post", confirm_cloud=True, cloud_model=REMOTE),
        "plan": lambda: made.services.new_session.draft_plan("Write a post", confirm_cloud=True, cloud_model=REMOTE),
        "export": lambda: made.services.office_package_chat.draft(install_office(made.services), "Share it",
                                                                  confirm_cloud=True, cloud_model=REMOTE),
        "import": lambda: made.services.office_package_chat.explain(
            OfficeDraftServices(made.services).stage(OFFICE)["stage_id"], confirm_cloud=True, cloud_model=REMOTE),
    }
    answer = calls[use]()
    assert answer["reason"] == "cloud_confirmation_required" and answer["model"] == OTHER_REMOTE and made.calls == []
    made.choose(REMOTE)                         # the model the yes was for is in use again: the same yes is enough
    try:
        calls[use]()
    except ServiceError:                        # this test's adapter gives no plan
        assert use == "plan"
    assert set(made.calls) == {"gemini"}


@needs_node
def test_the_page_says_which_model_the_yes_was_for():
    out = run_node(f"""
      const ns = await import({json.dumps((JS / "new-session-model.js").as_uri())});
      const ex = await import({json.dumps((OFFICES / "export-assistant-model.js").as_uri())});
      const im = await import({json.dumps((OFFICES / "import-assistant-model.js").as_uri())});
      const held = ns.createSecretReview({{ text: "a", requestText: "a", confirmCloud: true, approvalId: "p", cloudModel: "m1" }});
      const yes = {{ confirmCloud: true, cloudModel: "m1" }};
      const no = {{ confirmCloud: false, cloudModel: "m1" }};
      console.log(JSON.stringify({{
        yes: [ns.interpretBody("a", yes), ex.draftBody("a", yes), im.explainBody("a", yes)].map((body) => body.cloud_model),
        no: [ns.interpretBody("a", no), ex.draftBody("a", no), im.explainBody("a", no)].map((body) => "cloud_model" in body),
        resend: ns.interpretBody("a", ns.secretResendRequest(held)),
      }}));
    """)
    assert out["yes"] == ["m1"] * 3 and out["no"] == [False] * 3
    assert out["resend"] == {"text": "a", "confirm_cloud": True, "cloud_model": "m1", "approval_id": "p"}


def test_new_chat_asks_again_when_the_server_does_not_take_the_yes():
    text = (JS / "new-session.js").read_text(encoding="utf-8")
    body = text[text.index("async function answerCloud("):text.index("async function resendSecret(")]
    assert body.count('queuePendingCloud({ text, requestText, entries, interpretation') == 2
    assert 'interpretText(requestText, true, "", cloudModel)' in body
    for name in ("export", "import"):
        view = (OFFICES / f"{name}-assistant.js").read_text(encoding="utf-8")
        assert view.count("cloudModel: confirmedModel.current") == 2


# --- a private area ----------------------------------------------------------------------------------------------------------

def test_a_private_office_never_uses_the_remote_model_that_was_chosen(world, monkeypatch):
    made = world()
    office = install_office(made.services)
    stage = OfficeDraftServices(made.services).stage(OFFICE)["stage_id"]
    made.choose(REMOTE)
    monkeypatch.setattr(made.services.offices, "privacy", lambda office_id: {
        "local_only": True, "areas": [{"id": "menu", "data_class": "sensitive", "cloud_effective": False}]})
    monkeypatch.setattr(made.services.office_package_chat, "_protected", lambda material: (True, False))
    monkeypatch.setattr(made.services.offices, "area_class", lambda bundle: "sensitive")
    chat = made.services.office_package_chat
    assert chat.draft(office, "Share it", confirm_cloud=True)["reason"] == "office_not_normal"
    assert chat.explain(stage, confirm_cloud=True)["reason"] == "office_not_normal"
    assert made.services.new_session.interpret("Write", confirm_cloud=True, office=office)["reason"] == "office_not_normal"
    plan = made.services.new_session.draft_plan("Write", confirm_cloud=True, office=office)
    assert (plan["planner"], plan["fallback_reason"]) == ("deterministic", "office_not_normal")
    assert made.calls == []


def test_a_private_office_that_started_with_the_local_model_stays_local(world, monkeypatch):
    made = world()
    office = install_office(made.services)
    monkeypatch.setattr(made.services.offices, "area_class", lambda bundle: "sensitive")
    made.adapters["ollama"].during = lambda: made.choose(REMOTE)
    made.services.new_session.interpret("Write", confirm_cloud=True, office=office)
    assert made.calls and set(made.calls) == {"ollama"}


# --- the setting ------------------------------------------------------------------------------------------------------------

def test_without_a_choice_the_configuration_decides_and_nothing_is_written(world):
    made = world()
    view = made.view()
    assert (view["model"], view["source"], view["configured"], view["ignored"]) == (LOCAL, "config", LOCAL, None)
    assert "draft_model" not in load_file(made.settings.local_dir)
    made.settings.gui_new_session_model = REMOTE
    assert draft_model_in_use(made.services) == REMOTE


def test_the_list_says_local_or_cloud_the_cost_and_why_one_cannot_be_chosen(world):
    made = world(gemini_api_key="", openai_api_key="example-key")
    rows = {row["id"]: row for row in made.view()["models"]}
    assert set(rows) == {model_id for model_id, spec in made.services.system.catalog.models.items()
                         if spec.provider in ("ollama", "gemini", "openai")}
    assert {key: rows[LOCAL][key] for key in ("provider", "tier", "may_cost", "available", "reason")} == {
        "provider": "ollama", "tier": "local", "may_cost": False, "available": True, "reason": None}
    assert {key: rows[REMOTE][key] for key in ("provider", "tier", "may_cost", "available", "reason")} == {
        "provider": "gemini", "tier": "cloud", "may_cost": True, "available": False, "reason": "key_missing"}
    assert rows[OTHER_REMOTE]["reason"] == "disabled"
    for refused, reason in ((REMOTE, "key_missing"), (OTHER_REMOTE, "disabled")):
        with pytest.raises(ServiceError) as caught:
            made.choose(refused)
        assert caught.value.status == 409 and caught.value.details["reason"] == reason
    assert "draft_model" not in load_file(made.settings.local_dir)
    assert "example-key" not in json.dumps(made.view())


def test_a_provider_without_a_model_name_or_that_does_not_answer_cannot_be_chosen(world, monkeypatch):
    made = world(openai_api_key="example-key", openai_enabled=True)
    assert {row["id"]: row["reason"] for row in made.view()["models"]}[OTHER_REMOTE] == "model_not_set"
    state = {"reason": "unreachable"}
    monkeypatch.setattr(made.services.connections, "snapshot", lambda: {"connections": [
        {"id": "ollama", "measured": True, **state}, {"id": "gemini", "measured": False}]})
    assert {row["id"]: row["reason"] for row in made.view()["models"]}[LOCAL] == "unreachable"
    with pytest.raises(ServiceError):
        made.choose(LOCAL)
    state.update(saved=True)            # the result of an earlier run is not what Ollama does now
    assert made.choose(LOCAL)["source"] == "gui"


def test_a_saved_model_that_left_the_catalog_is_ignored_and_said(world):
    made = world()
    made.choose(REMOTE)
    path = made.settings.local_dir / GUI_SETTINGS_FILE
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["draft_model"]["model"] = "gone_model"
    path.write_text(json.dumps(saved), encoding="utf-8")
    view = made.view()
    assert (view["model"], view["source"], view["ignored"]) == (LOCAL, "config", "gone_model")
    ask(made.services, "office")
    assert made.calls == ["ollama"]
    assert made.choose(None)["ignored"] is None
    for broken in ("cloud_fast", {"model": 4, "at": "x", "by": "y"}, {"model": "cloud_fast"}):
        path.write_text(json.dumps({"draft_model": broken}), encoding="utf-8")
        assert made.view()["source"] == "config" and draft_model_in_use(made.services) == LOCAL


def test_a_chosen_model_that_lost_its_key_is_kept_and_never_swapped(world):
    made = world()
    made.choose(REMOTE)
    made.settings.gemini_api_key = ""
    view = made.view()
    assert (view["model"], view["source"]) == (REMOTE, "gui")
    assert next(row for row in view["models"] if row["id"] == REMOTE)["reason"] == "key_missing"


def test_only_the_person_at_the_gui_writes_the_choice(world):
    made = world()
    for actor, channel in (("user:ana", "gui"), ("user:gui", "api"), ("system:worker", "gui")):
        with pytest.raises(ServiceError) as caught:
            made.choose(REMOTE, actor=actor, channel=channel)
        assert caught.value.status == 422
    for value in ("", "missing", 3, True):
        with pytest.raises(ServiceError) as caught:
            made.choose(value)
        assert caught.value.status == 422
    with pytest.raises(ServiceError):
        made.services.gui_settings.set_value("draft_model", REMOTE)
    assert made.choose(REMOTE)["model"] == REMOTE
    assert load_file(made.settings.local_dir)["draft_model"]["by"] == "user:gui@gui"
    made.services.gui_settings.set_mode("advanced")              # another setting keeps the choice
    assert made.view()["model"] == REMOTE


def test_the_route_needs_the_token_and_works_without_a_restart(world):
    made = world()
    token = ensure_token(made.settings.gui_token_file)
    client, auth = TestClient(create_app(services=made.services), base_url="http://localhost"), {"Authorization": f"Bearer {token}"}
    assert client.get(ROUTE).status_code == 401 and client.put(ROUTE, json={"model": REMOTE}).status_code == 401
    for body in ({}, {"model": 3}, {"model": REMOTE, "actor": "system"}, {"model": "missing"}):
        assert client.put(ROUTE, json=body, headers=auth).status_code == 422
    assert client.get(ROUTE, headers=auth).json()["model"] == LOCAL
    saved = client.put(ROUTE, json={"model": REMOTE}, headers=auth)
    assert saved.status_code == 200 and (saved.json()["model"], saved.json()["source"]) == (REMOTE, "gui")
    asked = client.post("/gui/api/new-session/interpret", json={"text": "Write a post"}, headers=auth).json()
    assert (asked["reason"], asked["model"]) == ("cloud_confirmation_required", REMOTE)
    assert client.put(ROUTE, json={"model": None}, headers=auth).json()["source"] == "config"
    assert made.calls == []


# --- the block of the page ---------------------------------------------------------------------------------------------------

def row(model_id, name, provider, tier="cloud", reason=None):
    return {"id": model_id, "name": name, "provider": provider, "tier": tier, "may_cost": tier != "local",
            "available": reason is None, "reason": reason}


ROWS = [row(LOCAL, "qwen3:8b", "ollama", "local"), row(REMOTE, "gemini-example", "gemini"),
        row(OTHER_REMOTE, "gpt-example", "openai", reason="key_missing")]
PAYLOAD = {"model": LOCAL, "source": "config", "configured": LOCAL, "ignored": None, "models": ROWS}
CHOSEN = {**PAYLOAD, "model": REMOTE, "source": "gui"}

BLOCK = r"""
      const block = () => allElements(root).find((node) => hasClass(node, "apps-draft-model")) || null;
      const rows = () => allElements(block()).filter((node) => hasClass(node, "apps-draft-choice"));
      const choices = () => rows().map((node) => ({ text: words(node), checked: node.getAttribute("aria-pressed") === "true", disabled: Boolean(node.disabled) }));
      const bodies = [];
      const plain = globalThis.fetch;
      globalThis.fetch = (path, options = {}) => { if (options.method === "PUT") bodies.push([path, JSON.parse(options.body)]); return plain(path, options); };
      server.snapshot = { connections: [{ id: "ollama", kind: "model", measured: true, available: true, reachable: true, checked_at: now },
        { ...codex }] };
      const DRAFT = "/gui/api/settings/draft-model";
"""


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("language,title,first,second,third,folded", [
    ("en", "Who prepares the drafts", "On this computer · no charge per use", "In the cloud · may cost money", "No API key is configured.", "Not set up (1)"),
    ("es", "Quién prepara los borradores", "En este equipo · sin cobro por uso", "En la nube · puede costar dinero", "Falta configurar la clave.", "Sin configurar (1)"),
])
def test_the_block_lists_each_model_with_its_place_cost_and_reason(mode, language, title, first, second, third, folded):
    out = run_node(PAGE + BLOCK + f"""
      server[DRAFT] = {json.dumps(PAYLOAD)};
      open({json.dumps(mode)}, {json.dumps(language)});
      await waitUntil(() => block() && rows().length === 3, 5000, "the block");
      const fold = allElements(block()).find((node) => hasClass(node, "apps-draft-off"));
      console.log(JSON.stringify({{ text: words(block()), choices: choices(), buttons: buttons(block()).filter((node) => !hasClass(node, "apps-draft-choice")).map((node) => node.textContent.trim()),
        fold: [words(allElements(fold).find((node) => node.localName === "summary")), rows().map((node) => allElements(fold).includes(node))] }}));
      render(null, root);
    """)
    assert title in out["text"]
    assert [item["checked"] for item in out["choices"]] == [True, False, False]
    assert [item["disabled"] for item in out["choices"]] == [False, False, True]
    assert "qwen3:8b" in out["choices"][0]["text"] and "Ollama" in out["choices"][0]["text"] and first in out["choices"][0]["text"]
    assert "gemini-example" in out["choices"][1]["text"] and REMOTE in out["choices"][1]["text"] and second in out["choices"][1]["text"]
    assert third in out["choices"][2]["text"]
    assert out["fold"] == [folded, [False, False, True]]                      # UX-T37: only what cannot be used is folded, and counted
    assert not any("config" in label.lower() for label in out["buttons"])     # nothing chosen: nothing to clear


@needs_node
def test_one_model_with_several_entries_in_the_catalog_is_one_row():
    twins = [row(LOCAL, "qwen3:8b", "ollama", "local"), row("local_reasoning", "qwen3:8b", "ollama", "local"),
             row(REMOTE, "gemini-example", "gemini", reason="key_missing"), row("gemini_fast", "gemini-example", "gemini"),
             row(OTHER_REMOTE, "configure-me", "openai", reason="key_missing")]
    out = run_node(f"""
      const m = await import({json.dumps((APPS / 'model.js').as_uri())});
      const rows = (change) => {{ const view = m.draftModelView({{ ...{json.dumps({**PAYLOAD, "models": twins})}, ...change }});
        return [...view.models, ...view.off].map((item) => [item.id, item.name, item.checked]); }};
      console.log(JSON.stringify({{ first: rows({{}}), other: rows({{ model: "local_reasoning" }}) }}));
    """)
    assert out["first"] == [[LOCAL, "qwen3:8b", True], ["gemini_fast", "gemini-example", False], [OTHER_REMOTE, "OpenAI", False]]
    assert out["other"][0] == ["local_reasoning", "qwen3:8b", True]      # the entry in use always stays in view


@needs_node
def test_choosing_saves_at_once_and_the_configured_one_comes_back():
    out = run_node(PAGE + BLOCK + f"""
      server[DRAFT] = {json.dumps(PAYLOAD)};
      open("simple");
      await waitUntil(() => block() && rows().length === 3, 5000, "the block");
      server[DRAFT] = {json.dumps(CHOSEN)};
      rows()[1].emit("click");
      await waitUntil(() => choices()[1].checked, 5000, "the choice");
      const chosen = words(block());
      server[DRAFT] = {json.dumps(PAYLOAD)};
      button(block(), "Use the configured model").emit("click");
      await waitUntil(() => choices()[0].checked, 5000, "the configured one");
      console.log(JSON.stringify({{ bodies, chosen, after: Boolean(button(block(), "Use the configured model")) }}));
      render(null, root);
    """)
    assert out["bodies"] == [[ROUTE, {"model": REMOTE, "app": None}], [ROUTE, {"model": None, "app": None}]]      # UX-T37: a model takes the mark off an app
    assert "Saved" in out["chosen"] and out["after"] is False


@needs_node
def test_a_refused_choice_keeps_the_saved_one_and_says_why():
    out = run_node(PAGE + BLOCK + f"""
      server[DRAFT] = {json.dumps(PAYLOAD)};
      open("simple");
      await waitUntil(() => block() && rows().length === 3, 5000, "the block");
      const before = globalThis.fetch;
      globalThis.fetch = async (path, options = {{}}) => options.method === "PUT"
        ? {{ ok: false, status: 409, json: async () => ({{ detail: {{ code: "invalid_state", message: "no", details: {{ reason: "unreachable" }} }} }}) }}
        : before(path, options);
      rows()[1].emit("click");
      const alert = () => allElements(block()).find((node) => node.getAttribute("role") === "alert");
      await waitUntil(alert, 5000, "the reason");
      await settle();
      console.log(JSON.stringify({{ alert: words(alert()), choices: choices() }}));
      render(null, root);
    """)
    assert "Not responding." in out["alert"]
    assert [item["checked"] for item in out["choices"]] == [True, False, False]


@needs_node
@pytest.mark.parametrize("language,said", [("en", "is no longer in the list"), ("es", "ya no está en la lista")])
def test_a_model_that_left_the_list_is_said(language, said):
    out = run_node(PAGE + BLOCK + f"""
      server[DRAFT] = {json.dumps({**PAYLOAD, "ignored": "gone_model"})};
      open("simple", {json.dumps(language)});
      await waitUntil(() => block() && rows().length === 3, 5000, "the block");
      console.log(JSON.stringify(words(block())));
      render(null, root);
    """)
    assert "gone_model" in out and said in out


@needs_node
def test_the_block_reads_again_when_a_provider_answers():
    out = run_node(PAGE + BLOCK + f"""
      server[DRAFT] = {json.dumps({**PAYLOAD, "models": [row(LOCAL, "qwen3:8b", "ollama", "local", "unreachable"), *ROWS[1:]]})};
      server.snapshot.connections[0] = {{ id: "ollama", kind: "model", measured: true, available: false, reachable: false, reason: "unreachable", checked_at: old }};
      hold.add("check:ollama");
      open("simple");
      await waitUntil(() => block() && rows().length === 3, 5000, "the block");
      const local = () => choices().find((item) => item.text.startsWith("qwen3:8b"));      // UX-T37: it is folded until it answers
      const before = local();
      server[DRAFT] = {json.dumps(PAYLOAD)};
      (await take("check:ollama")).answer({{ id: "ollama", kind: "model", measured: true, available: true, reachable: true, reason: null, checked_at: now }});
      await waitUntil(() => !local().disabled, 5000, "Ollama ready");
      console.log(JSON.stringify({{ before, after: local() }}));
      render(null, root);
    """)
    assert out["before"]["disabled"] is True and "Not responding." in out["before"]["text"]
    assert out["after"]["disabled"] is False


@needs_node
def test_every_text_and_help_of_the_block_is_in_both_languages():
    out = run_node(f"""
      Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "en-US" }}, configurable: true }});
      const {{ default: texts }} = await import({json.dumps((APPS / 'i18n.js').as_uri())});
      const {{ HELP }} = await import({json.dumps((APPS / 'help.js').as_uri())});
      const mine = (table) => Object.keys(table).filter((key) => key.startsWith("ext.apps.draft_model.")).sort();
      console.log(JSON.stringify({{ en: mine(texts.en), es: mine(texts.es),
        same: mine(texts.en).filter((key) => texts.en[key] === texts.es[key]),
        help: ["apps.draft_model", "apps.draft_model_clear"].map((topic) => [Boolean(HELP[topic]), Boolean(texts.es["help." + topic])]) }}));
    """)
    assert out["en"] and out["en"] == out["es"]
    assert out["same"] == []
    assert out["help"] == [[True, True], [True, True]]


def test_the_page_adds_no_inline_html_or_style():
    source = (APPS / "index.js").read_text(encoding="utf-8")
    assert "innerHTML" not in source and "style=" not in source


def test_a_recipe_service_without_the_gui_settings_uses_the_configured_model():
    service = CliRecipeServices(SimpleNamespace(settings=SimpleNamespace(gui_new_session_model="example-model")))
    assert draft_model_in_use(service._services) == "example-model"


EDGE_PAGE = """<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/extensions/apps/style.css"></head>
<body><div id="app"></div><script type="module">
const draft = __PAYLOAD__;
// UX-T37: two active apps, one of them without quota, and one that is off; the app of `draft` is marked.
const ids = ["claude_cli", "codex_cli", "copilot_cli"], day = new Date(Date.now() + 86400000).toISOString();
const app = (id) => ({ id, kind: "executor", measured: true, installed: true, session: "signed_in", checked_at: new Date().toISOString(),
  ...(id === "claude_cli" ? { available: true } : id === "codex_cli" ? { available: false, reason: "limit_reached", limit: { resets_at: day } } : { available: false, reason: "disabled", missing_step: "enable" }) });
globalThis.fetch = async (path) => ({ ok: true, status: 200, json: async () => String(path).includes("draft-model") ? draft
  : String(path).includes("/executors/activations") ? { executors: ids.map((id) => ({ id, state: id === "copilot_cli" ? "ready" : "active" })) }
  : String(path).includes("cached=1") ? { connections: [{ id: "ollama", kind: "model", measured: true, available: true, reachable: true,
      checked_at: new Date().toISOString() }, ...ids.map(app)] } : {} });
const { setLanguage } = await import("/js/i18n.js");
const { setCurrentMode } = await import("/js/gui-mode.js");
const { AppsView } = await import("/extensions/apps/index.js");
const { render, html } = await import("/vendor/htm-preact-standalone.module.js");
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
window.measure = async (mode, language, marked) => {
  draft.app = marked;
  render(null, document.getElementById("app"));
  setLanguage(language); setCurrentMode(mode);
  render(html`<${AppsView} token="fake" />`, document.getElementById("app"));
  for (let i = 0; i < 600 && document.querySelectorAll(".apps-draft-choice").length !== 5; i += 1) await pause(50);
  await pause(200);
  const block = document.querySelector(".apps-draft-model"), fold = block.querySelector(".apps-draft-off");
  const shut = !fold.open && !fold.querySelector(".apps-draft-choice").checkVisibility();
  fold.open = true;
  await pause(100);
  const tops = [...block.querySelectorAll(".apps-draft-choice")].map((node) => node.getBoundingClientRect().top);
  const low = [...block.querySelectorAll(".apps-draft-choice, button.btn, summary")].map((node) => node.getBoundingClientRect())
    .filter((box) => box.height < 44 || box.width < 44).length;
  const edge = block.getBoundingClientRect().right;
  return { mode, language, choices: tops.length, low, shut, sorted: tops.every((top, at) => !at || top > tops[at - 1]),
    first: [...block.querySelectorAll(".apps-draft-choice strong")].map((node) => node.textContent),
    on: [...block.querySelectorAll('.apps-draft-choice[aria-pressed="true"] strong')].map((node) => node.textContent),
    overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    out: [...block.querySelectorAll("*")].filter((node) => node.getBoundingClientRect().right > edge + 1).length,
    clear: Boolean(block.querySelector("button.btn")) };
};
window.ready = true;
</script></body></html>""".replace("__PAYLOAD__", json.dumps({
    **CHOSEN, "ignored": "gone_model",
    "models": [ROWS[0], {**ROWS[1], "name": "gemini-example-with-a-very-long-model-name-that-never-ends-preview"}, ROWS[2]]}))

EDGE_RUN = EDGE_CLOSE_JS + r"""
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
const [url, edge, profile] = process.argv.slice(1);
const browser = spawn(edge, ["--headless=new", "--disable-gpu", "--no-first-run", "--remote-debugging-port=0",
  `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
let port = 0;
try {
  for (let i = 0; i < 300 && !port; i += 1) {
    try { port = Number(readFileSync(profile + "/DevToolsActivePort", "utf8").split("\n")[0]); } catch { await pause(100); }
  }
  const target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((item) => item.type === "page");
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = () => reject(new Error("page socket")); });
  let id = 0; const waiting = new Map();
  socket.onmessage = ({ data }) => { const message = JSON.parse(data); if (waiting.has(message.id)) { waiting.get(message.id)(message); waiting.delete(message.id); } };
  const send = (method, params = {}) => new Promise((resolve) => { waiting.set(++id, resolve); socket.send(JSON.stringify({ id, method, params })); });
  const evaluate = async (expression) => {
    const { result } = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
    return result.result.value;
  };
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url });
  for (let i = 0; i < 300; i += 1) {
    if (await evaluate(`Boolean(window.ready) && __STYLES__`)) break;
    await pause(100);
  }
  const cases = [];
  for (const [mode, language, marked] of [["simple", "es", "codex_cli"], ["simple", "en", "codex_cli"], ["advanced", "es", ""]]) {
    cases.push(await evaluate(`window.measure("${mode}", "${language}", "${marked}")`));
  }
  console.log(JSON.stringify(cases));
  socket.close();
} finally { await closeEdge(browser, port); }
""".replace("__STYLES__", STYLES_IN_JS)


@needs_node
@needs_edge
def test_in_edge_the_block_fits_at_390_px_with_44_px_targets(tmp_path):
    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path != "/uxt28.html":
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
        done = subprocess.run([NODE, "--input-type=module", "-e", EDGE_RUN, f"http://127.0.0.1:{server.server_address[1]}/uxt28.html",
                               str(EDGE), str(tmp_path / "edge-profile")], capture_output=True, text=True, encoding="utf-8", timeout=150)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    cases = json.loads(done.stdout)
    assert len(cases) == 3
    long = "gemini-example-with-a-very-long-model-name-that-never-ends-preview"
    for case in cases:
        assert case["choices"] == 5 and case["clear"] and case["low"] == 0 and case["overflow"] <= 0 and case["out"] == 0, case
        assert case["shut"] and case["sorted"] and case["first"] == ["Claude", "Codex", "qwen3:8b", long, "gpt-example"], case      # UX-T37
    assert [case["on"] for case in cases] == [["Codex"], ["Codex"], [long]]
