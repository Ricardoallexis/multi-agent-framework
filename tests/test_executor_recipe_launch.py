# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T21c, server side: a CLI recipe the person activated can be launched from the GUI, and from nowhere else.

The services are the real ones (the registry loads the recipe adapters through ``cli_recipes.adapters()``); the recipe's
program is a fake launcher (``examplecli`` style, ``tests/fixtures/recipe/fake_cli.py``) in ``tmp_path``. No real AI CLI
is started, and no real setting, token or folder is read. The safety checks the review looks at:

- a recipe runs only while the person's activation is in force (off, paused or not valid: no launch, no program call);
- the profile selector never picks a recipe (its mode is ``manual``);
- a held task is never handed to a recipe (policy ``never``), whatever the stored policy says;
- the API and the CLI never launch a recipe (409 ``recipe_gui_only``), and the only callers of ``run_task`` stay the same;
- no event payload carries the task text beyond the task's own events.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.executors import process
from multiagent.executors.recipe import recipe_sha256, validate_recipe
from multiagent.gui.token import ensure_token
from multiagent.routing.executor_capabilities import VerifiedOperatorContext
from multiagent.services import ApplicationServices, handoff
from launch_click_helpers import post_with_click
from test_executor_recipe_service import (HELP_JSON, MARKER, OBJECTIVE, REAL_CLIS, Fake, file_recipe, json_stdout,
                                          stdin_recipe)

ROOT = Path(__file__).resolve().parents[1]
GUI_LAUNCH = "/gui/api/executors/launch"
RID = "recipe_fakeagent"
NAME = "Fake agent"


def store_recipe(services, raw: dict, help_text: str) -> str:
    """Write a recipe as the GUI would have saved it (validated, with its digest), without reading any help."""
    checked = validate_recipe(raw, help_text=help_text)
    entries = services.cli_recipes._entries()
    entries[checked.id] = {**checked.to_dict(), "recipe_sha256": recipe_sha256(checked), "help_args": "--help",
                           "help_subcommand": None, "created_at": "2026-12-10T12:00:00+00:00", "created_by": "user:gui",
                           "updated_at": "2026-12-10T12:00:00+00:00", "updated_by": "user:gui"}
    services.cli_recipes._write(entries)
    services.assignment.reset_registry()
    return checked.id


def activate(services, executor_id: str) -> None:
    """The person's «Activate»: the one-use approval is decided straight through the service double, as the other tests do."""
    activations = services.executor_activations
    asked = activations.request(executor_id)
    services.user_approvals.decide(asked["approval_id"], "approve")
    activations.activate(executor_id, asked["approval_id"])


@pytest.fixture(autouse=True)
def never_a_real_cli(monkeypatch):
    real_resolve, real_find = process.resolve_executable, process.find_executable

    def resolve(name, cwd):
        if Path(name).stem.lower() in REAL_CLIS:
            pytest.fail(f"a test tried to run a real AI CLI ({name!r})")
        return real_resolve(name, cwd)

    def find(name, **kwargs):
        if name in REAL_CLIS:
            pytest.fail(f"a test looked up a real AI CLI ({name!r})")
        return real_find(name, **kwargs)

    monkeypatch.setattr(process, "resolve_executable", resolve)
    monkeypatch.setattr(process, "find_executable", find)


@pytest.fixture
def world(tmp_path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings)
    fake = Fake(tmp_path / "fake", "fakeagent")
    fake.respond(stdout=json_stdout())
    store_recipe(services, file_recipe(fake.program), HELP_JSON)
    token = ensure_token(settings.gui_token_file)
    client = TestClient(create_app(services=services), base_url="http://localhost")
    yield SimpleNamespace(services=services, fake=fake, client=client, tmp=tmp_path,
                          auth={"Authorization": f"Bearer {token}"})
    client.close()
    services.runs.close()


def launch(world, executor_id=RID, task=OBJECTIVE, **extra):
    body = {"task": task, "executor_id": executor_id, "model": "fake-model-1", "effort": "low", "confirmed": True, **extra}
    return post_with_click(world.client, world.services, GUI_LAUNCH, json=body, headers=world.auth)   # SEC-T09


def launched_tasks(world) -> list[dict]:
    return [task for task in world.services.tasks.list_tasks() if task["id"].startswith("gui-executor-")]


def reason_of(response) -> str:
    detail = response.json()["detail"]
    return str((detail.get("details") or {}).get("reason") or detail.get("code"))


# --------------------------------------------------------------------------- the registry loads the recipes (points 1 and 2)

def test_the_registry_describes_a_valid_recipe_as_manual_and_only_enabled_while_activated(world):
    registry = world.services.assignment.registry
    inactive = registry.get(RID)
    assert inactive is not None and inactive.surface == "recipe_cli" and inactive.mode == "manual"
    assert inactive.enabled is False and list(inactive.transports) == ["cli"]
    assert registry.resolve(RID).adapter_id == RID

    activate(world.services, RID)
    active = world.services.assignment.registry.get(RID)
    assert active.enabled is True and active.mode == "manual"      # activation never makes it automatic

    world.services.executor_activations.pause_agent(RID, [{"field": "recipe", "from": "a", "to": "b"}])
    assert world.services.assignment.registry.get(RID).enabled is False


def test_an_invalid_recipe_gets_no_adapter_and_no_declaration(world):
    document = json.loads(world.services.cli_recipes._file.read_text(encoding="utf-8"))
    document["recipes"][RID]["argv"][0] = "different"                 # the digest no longer matches: not valid
    world.services.cli_recipes._file.write_text(json.dumps(document), encoding="utf-8")
    world.services.assignment.reset_registry()
    assert world.services.cli_recipes.is_valid(RID) is False
    assert world.services.cli_recipes.adapters() == []
    assert world.services.cli_recipes.declarations([RID]) == {}
    assert world.services.assignment.registry.get(RID) is None


def test_declarations_never_replace_an_id_the_catalog_already_declares(world):
    catalog = copy.deepcopy(world.services.system.catalog.executor_routing)
    assert not [key for key in catalog["executors"] if key.startswith("recipe_")]
    catalog["executors"][RID] = {"surface": "claude_cli", "enabled": False}
    declared = world.services.executor_activations.apply_to_config(catalog)["executors"]
    assert declared[RID] == {"surface": "claude_cli", "enabled": False}      # the catalog's own entry wins
    plain = world.services.executor_activations.apply_to_config(
        copy.deepcopy(world.services.system.catalog.executor_routing))["executors"]
    assert plain[RID]["surface"] == "recipe_cli" and plain[RID]["adapter_id"] == RID
    assert plain[RID]["enabled"] is False and plain[RID]["transports"] == ["cli"]


def test_removing_a_recipe_takes_it_out_of_the_registry_at_once(world):
    activate(world.services, RID)
    assert world.services.assignment.registry.get(RID).enabled is True
    world.services.cli_recipes.remove(RID, actor="user:gui")
    assert world.services.assignment.registry.get(RID) is None


def test_choosing_another_program_pauses_the_activation_and_leaves_the_registry_without_a_running_recipe(world):
    activate(world.services, RID)
    other = world.tmp / "tools" / "othercli.exe"
    other.parent.mkdir()
    other.write_bytes(b"fake")
    world.services.cli_recipes.pick(RID, picker=lambda **kwargs: str(other), actor="user:gui")
    assert world.services.executor_activations.active_recipe_ids() == []
    descriptor = world.services.assignment.registry.get(RID)
    assert descriptor is None or descriptor.enabled is False      # the new program has no saved help yet: not valid


# --------------------------------------------------------------------------- criterion 1: an activated recipe launches

def test_an_activated_valid_recipe_launches_from_the_gui_route_and_ends_submitted(world):
    activate(world.services, RID)
    response = launch(world)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["launch"]["outcome"] == "submitted", body["launch"].get("evidence")
    argv = body["launch"]["command"]["argv"]
    assert argv[1:] == ["run", "--format", "json", "--model", "fake-model-1", "--effort", "low", "--cwd", "<path>",
                        "--prompt-file", "<path>", argv[-1]]
    assert argv[-1] in ("--read-only", "--allow-writes")
    assert len(world.fake.calls()) == 1
    assert body["status"]["request"]["executor_id"] == RID
    assert body["status"]["request"]["executor_label"] == NAME
    assert world.services.tasks.get_task(body["task_id"])["state"] == "submitted"


def test_the_launch_status_and_the_launch_list_name_the_recipe_and_fall_back_to_its_id(world):
    activate(world.services, RID)
    task_id = launch(world).json()["task_id"]
    status = world.client.get(f"/gui/api/executors/launch/{task_id}", headers=world.auth).json()
    assert status["request"]["executor_label"] == NAME
    listed = world.client.get("/gui/api/executors/launches", headers=world.auth).json()["launches"]
    assert [item["executor_label"] for item in listed if item["task_id"] == task_id] == [NAME]
    world.services.cli_recipes.remove(RID, actor="user:gui")           # the recipe is gone: the id is the name
    status = world.client.get(f"/gui/api/executors/launch/{task_id}", headers=world.auth).json()
    assert status["request"]["executor_label"] == RID
    listed = world.client.get("/gui/api/executors/launches", headers=world.auth).json()["launches"]
    assert [item["executor_label"] for item in listed if item["task_id"] == task_id] == [RID]


# --------------------------------------------------------------------------- criterion 2: only while activated

def test_a_recipe_the_person_never_activated_does_not_launch(world):
    response = launch(world)
    assert response.status_code == 409 and reason_of(response) == "executor_disabled"
    assert world.fake.calls() == []
    # SEC-T09: an app that is off is known before the click, so no task is made and no click is asked.
    assert launched_tasks(world) == []
    assert [event for event in world.services.tasks.store.events(limit=500)
            if event["type"] == "user_approval.requested"] == []


def test_a_paused_recipe_does_not_launch(world):
    activate(world.services, RID)
    world.services.executor_activations.pause_agent(RID, [{"field": "recipe", "from": "a", "to": "b"}])
    response = launch(world)
    assert response.status_code == 409 and reason_of(response) in {"executor_paused_changed", "executor_disabled"}
    assert world.fake.calls() == []
    assert all(task["status"] == "cancelled" for task in launched_tasks(world))


def test_a_program_that_changed_after_activation_pauses_and_does_not_launch(world):
    activate(world.services, RID)
    Path(world.services.cli_recipes.get(RID)["program"]).write_bytes(b"@echo off\r\nrem changed\r\n")
    response = launch(world)
    assert response.status_code == 409 and reason_of(response) == "executor_paused_changed"
    assert world.fake.calls() == []


def test_a_recipe_that_stopped_being_valid_does_not_launch(world):
    activate(world.services, RID)
    document = json.loads(world.services.cli_recipes._file.read_text(encoding="utf-8"))
    document["recipes"][RID]["name"] = "Renamed outside the GUI"     # the digest no longer matches
    world.services.cli_recipes._file.write_text(json.dumps(document), encoding="utf-8")
    world.services.assignment.reset_registry()
    before = world.services.tasks.list_groups()
    response = launch(world)
    assert response.status_code == 409 and reason_of(response) == "recipe_changed", response.text
    assert world.fake.calls() == []
    assert world.services.tasks.list_groups() == before and launched_tasks(world) == []     # refused before a task is made


def test_a_recipe_id_that_does_not_exist_is_unknown_and_creates_nothing(world):
    activate(world.services, RID)
    before = world.services.tasks.list_groups()
    for unknown in ("recipe_other", "recipe_", "recipe_fakeagent2"):
        response = launch(world, unknown)
        assert response.status_code == 422, unknown
        assert response.json()["detail"]["message"] == "Unknown executor"
    assert world.services.tasks.list_groups() == before and world.fake.calls() == []


def test_the_gui_still_needs_the_token_and_the_confirmation_for_a_recipe(world):
    activate(world.services, RID)
    body = {"task": OBJECTIVE, "executor_id": RID, "model": "fake-model-1", "confirmed": True}
    assert world.client.post(GUI_LAUNCH, json=body).status_code == 401
    unconfirmed = world.client.post(GUI_LAUNCH, headers=world.auth, json={**body, "confirmed": False})
    assert unconfirmed.status_code == 409 and unconfirmed.json()["detail"]["code"] == "confirmation_required"
    assert world.fake.calls() == []


def test_a_model_the_recipe_does_not_list_is_refused_before_the_program_runs(world):
    activate(world.services, RID)
    response = launch(world, model="other-model")
    assert response.status_code == 422 and response.json()["detail"]["details"]["code"] == "model_not_in_recipe", response.text
    assert world.fake.calls() == []
    assert all(task["status"] == "cancelled" for task in launched_tasks(world))


# --------------------------------------------------------------------------- criterion 4: the profile never picks it

def test_a_profile_preview_never_selects_an_activated_recipe(world):
    activate(world.services, RID)
    world.services.tasks.create_group("EXA", "Recipes", actor="user", authorized=True)
    world.services.tasks.create_task("EXA", "T1", "Read module", actor="user", objective=OBJECTIVE)
    config = copy.deepcopy(world.services.system.catalog.executor_routing)
    config["profiles"] = {"auto": {"version": 1, "enabled": True, "executor_ids": [RID], "permission_ceiling": []}}
    config["operator_boundary"] = {"operator_id": "ops", "authorized_aliases": ["agent:verified"],
                                   "claim_actor_alias": "agent:verified", "operator_grants": [],
                                   "alias_grants": {"agent:verified": []}}
    world.services.system.catalog.executor_routing = config
    world.services.assignment.reset_registry()
    assert world.services.assignment.registry.get(RID).enabled is True
    context = VerifiedOperatorContext("ops", "agent:verified", grants=frozenset(), provenance="synthetic", verified=True)

    decision = world.services.assignment.preview("T1", {"profile_id": "auto"}, context)["decision"]
    assert decision["selected_executor"] is None and decision["status"] != "selected"
    assert "executor_not_automatic" in decision["reason_codes"]
    assert world.fake.calls() == []


# --------------------------------------------------------------------------- criterion 5: never a delegate

def test_a_recipe_is_never_a_delegate_whatever_the_stored_policy_says():
    stored = handoff.Policy(candidates={RID: "no_ask", "recipe_cli": "no_ask", "claude_cli": "no_ask"})
    assert stored.candidate_policy(RID, "recipe_cli") == "never"
    assert stored.candidate_policy("recipe_anything", "recipe_cli") == "never"
    assert stored.candidate_policy(RID) == "no_ask"                       # by id alone, without the surface: unchanged
    assert stored.candidate_policy("claude_cli", "claude_cli") == "no_ask"
    assert handoff.Policy().candidate_policy("copilot_cli", "copilot_cli") == "ask"       # the others keep today's rule


def test_a_held_task_does_not_get_an_active_recipe_as_a_candidate(world):
    activate(world.services, RID)
    world.services.tasks.create_group("EXA", "Recipes", actor="user", authorized=True)
    world.services.tasks.create_task("EXA", "T1", "Read module", actor="user", objective=OBJECTIVE)
    task = world.services.tasks.get_task("T1")
    policy = handoff.Policy(candidates={RID: "no_ask", "recipe_cli": "no_ask"})
    with world.services.tasks.store.db.connect() as conn:
        found = world.services.executors._handoff_candidates(conn, task, {"executor_id": "claude_cli"}, policy)
    (recipe,) = [item for item in found if item.executor_id == RID]
    assert recipe.surface == "recipe_cli" and recipe.enabled is True
    assert recipe.policy == "never" and recipe.refusal() == "candidate_never"
    best = handoff.best_candidate(found) if hasattr(handoff, "best_candidate") else None
    assert best is None or best.executor_id != RID


# --------------------------------------------------------------------------- criterion 6: only from the GUI (option B)

def test_the_api_refuses_to_run_a_recipe_before_any_launch(world):
    activate(world.services, RID)
    world.services.tasks.create_group("EXA", "Recipes", actor="user", authorized=True)
    world.services.tasks.create_task("EXA", "T1", "Read module", actor="user", objective=OBJECTIVE)
    before = len(world.services.tasks.events(task_id="T1"))
    for executor_id in (RID, "recipe_other", "recipe_"):
        response = world.client.post("/api/v1/executors/run", json={"task_id": "T1", "executor_id": executor_id,
                                                                      "model": "fake-model-1"})
        assert response.status_code == 409, executor_id
        detail = response.json()["detail"]
        assert detail["code"] == "recipe_gui_only" and detail["details"]["reason"] == "recipe_gui_only"
    assert world.fake.calls() == [] and len(world.services.tasks.events(task_id="T1")) == before
    assert world.services.tasks.get_task("T1")["state"] == "open"


def test_the_api_refuses_to_resume_the_task_of_a_recipe(world):
    activate(world.services, RID)
    task_id = launch(world).json()["task_id"]
    calls = len(world.fake.calls())
    response = world.client.post("/api/v1/executors/resume", json={"task_id": task_id})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "recipe_gui_only"
    assert len(world.fake.calls()) == calls


def test_the_api_keeps_its_own_answers_for_the_other_apps(world):
    response = world.client.post("/api/v1/executors/run", json={"task_id": "T404", "executor_id": "claude_cli"})
    assert response.status_code != 409 or response.json()["detail"]["code"] != "recipe_gui_only"
    response = world.client.post("/api/v1/executors/resume", json={"task_id": "T404"})
    assert response.status_code != 409 or response.json()["detail"]["code"] != "recipe_gui_only"


def test_no_new_code_path_launches_an_executor_task():
    """The callers of the launch methods are the ones known when EXA-T21c was written; a new one must be reviewed here."""
    found = set()
    pattern = re.compile(r"\.(run_task|resume_task|resume_due|resume_met|handoff_task)\(")
    for path in (ROOT / "multiagent").rglob("*.py"):
        relative = path.relative_to(ROOT / "multiagent").as_posix()
        if relative in {"services/executors.py", "services/__init__.py"}:      # the service itself and its docstring example
            continue
        if pattern.search(path.read_text(encoding="utf-8")):
            found.add(relative)
    assert found == {"api.py", "gui/executor_launch_api.py",
                     "services/effort_check.py",      # the person-approved effort check of an app (EXA-T20c)
                     "services/app_draft.py",         # OFA-T12: a draft by a built-in app; needs the person's click, refuses recipes
                     "gui/approvals_api.py",          # a person approves a condition in the GUI (resume_met)
                     "services/watcher.py",           # the condition watcher: it leaves a recipe's wait alone
                     "services/review_chain.py"}      # ORQ-T72a/b: only the steps of a chain the person confirmed once


def test_the_cli_reaches_executors_only_through_the_api():
    source = (ROOT / "multiagent" / "cli.py").read_text(encoding="utf-8")
    assert "run_task(" not in source and "resume_task(" not in source
    assert 'f"/api/v1/executors/{args.executors_command}"' in source           # run and resume go through the API


# --------------------------------------------------------------------------- criterion 8: no task text in new events

def test_the_task_text_reaches_no_event_payload_beyond_the_tasks_own_events(world):
    activate(world.services, RID)
    task = f"Summarize the invented module {MARKER} and name the files."
    task_id = launch(world, task=task).json()["task_id"]
    with world.services.tasks.store.db.connect() as conn:
        rows = [dict(row) for row in conn.execute("SELECT type, payload_json, cause FROM team_events")]
    carrying = sorted({row["type"] for row in rows if MARKER in (row["payload_json"] or "") or MARKER in (row["cause"] or "")})
    assert all(kind.startswith("task.") for kind in carrying), carrying      # the task's own events, as before this card
    assert not [kind for kind in carrying if kind.startswith(("executor.", "cli_recipe.", "executor_activation"))]
    status = world.client.get(f"/gui/api/executors/launch/{task_id}", headers=world.auth).json()
    assert MARKER in status["request"]["objective"]                      # the status reads the task itself, as it did


# --------------------------------------------------------------------------- the other fake recipe, by stdin

def test_a_second_recipe_by_stdin_launches_too_and_only_its_own_program_runs(world):
    pipe = Fake(world.tmp / "pipe", "pipeagent")
    pipe.respond(stdout="Plain text answer.\n")
    store_recipe(world.services, stdin_recipe(pipe.program), __import__("test_executor_recipe_service").HELP_STDIN)
    activate(world.services, "recipe_pipeagent")
    response = launch(world, "recipe_pipeagent", model="pipe-small", effort=None)
    assert response.status_code == 200, response.text
    assert len(pipe.calls()) == 1 and world.fake.calls() == []
    assert response.json()["status"]["request"]["executor_label"] == "Pipe agent"


def test_resume_due_never_relaunches_a_recipe_task_held_by_a_limit(world):
    """The only caller of ``resume_due`` is this API: a held recipe task comes back only by a person's click in the GUI."""
    activate(world.services, RID)
    world.fake.respond(stderr="usage limit reached", exit_code=1)
    task_id = launch(world).json()["task_id"]
    task = world.services.tasks.get_task(task_id)
    assert task["state"] == "paused" and task["continuity"]["hold"]["executor_id"] == RID    # a recipe can be held
    world.services.executors.lift_pause(RID, actor="user:test")                               # ... and then it is due at once
    world.fake.respond(stdout=json_stdout())
    calls = len(world.fake.calls())
    for body in ({}, {"task_id": task_id}, {"dry_run": False, "limit": 1}):
        response = world.client.post("/api/v1/executors/resume-due", json=body)
        assert response.status_code == 200, response.text
        assert response.json()["resumed"] == []
        assert [item["task_id"] for item in response.json()["skipped"]] == [task_id]
        assert response.json()["skipped"][0]["why"] == "recipe_gui_only"
    response = world.client.post("/api/v1/executors/resume-due", json={"limit": 0})      # the same 422 the service gives
    assert response.status_code == 422 and len(world.fake.calls()) == calls
    assert len(world.fake.calls()) == calls
    assert world.services.tasks.get_task(task_id)["state"] == "paused"


# --------------------------------------------------------------------------- two more roads closed at review (option B)

def test_the_watcher_never_resumes_the_wait_of_a_recipe(tmp_path):
    from datetime import datetime, timezone

    from multiagent.services.watcher import WatcherProcess

    calls = []
    wait = {"task_id": "T1", "hold_id": "h1", "attempt": 1, "executor_id": RID, "due": True, "state": "waiting"}
    service = SimpleNamespace(check_waits=lambda **kw: {"waits": [dict(wait)]},
                              resume_met=lambda **kw: calls.append(kw) or {"resumed": [{"task_id": "T1"}]})
    watcher = WatcherProcess(tmp_path, service, integration_marker=tmp_path / "integration.lock",
                             integration_active=lambda: False, clock=lambda: datetime(2026, 1, 1, tzinfo=timezone.utc),
                             alive=lambda pid: pid == 123, pid=123)
    watcher.claim("T1", "h1", 1)
    state = watcher.tick()
    assert state["state"] == "attention" and state["reason"] == "recipe_gui_only"
    assert calls == [] and not list(tmp_path.glob("executor-*.lock"))


def test_the_decision_card_never_offers_a_recipe_as_a_delegate():
    from multiagent.gui import continuity_api

    rows = [{"executor_id": RID, "surface": "recipe_cli", "enabled": True, "available": True, "mode": "manual"},
            {"executor_id": "codex_cli", "surface": "codex_cli", "enabled": True, "available": True, "mode": "auto"}]
    services = SimpleNamespace(executors=SimpleNamespace(
        continuity_policy=lambda task_id: {"candidates": {RID: "no_ask", "recipe_cli": "no_ask"}},
        registry=SimpleNamespace(get=lambda executor_id: None)))
    found = continuity_api._candidates(services, {"executor_id": "claude_cli"}, {}, lambda model: None, {}, rows, "T1")
    assert [item["executor_id"] for item in found] == ["codex_cli"]


def test_the_api_never_hands_a_task_to_a_recipe(world):
    activate(world.services, RID)
    world.services.tasks.create_group("EXA", "Recipes", actor="user", authorized=True)
    world.services.tasks.create_task("EXA", "T1", "Read module", actor="user", objective=OBJECTIVE)
    response = world.client.post("/api/v1/executors/handoff", json={"task_id": "T1", "executor_id": RID})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "recipe_gui_only"
    assert world.fake.calls() == [] and world.services.tasks.get_task("T1")["state"] == "open"
