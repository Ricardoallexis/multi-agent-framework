# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SES-T04: explicitly approved GUI executor launches and status tracking."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.executors import process
from multiagent.executors.antigravity import NOTICE_ID, RUN_IN_PROGRESS
from multiagent.executors.claude import ClaudeAdapter
from multiagent.executors.codex import CodexExecutorAdapter
from multiagent.executors.copilot import CopilotAdapter
from multiagent.executors.registry import ExecutorRegistry
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from multiagent.services.assignment import AssignmentServices
from test_executor_antigravity import FakeAgy, good_run, make_adapter, usage_text
from test_executor_services import Fake
from session_fixtures import make_stores, write_claude

ROOT = Path(__file__).resolve().parents[1]
GUI_LAUNCH = "/gui/api/executors/launch"
EXECUTOR_IDS = ("claude_cli", "codex_cli", "copilot_cli", "antigravity_cli")
NODE = shutil.which("node")


class GuiWorld:
    def __init__(self, tmp_path: Path, monkeypatch):
        real_find = process.find_executable

        def guard(name, **kwargs):
            if name in ("claude", "codex", "copilot", "agy"):
                raise AssertionError(f"real executor lookup attempted: {name}")
            return real_find(name, **kwargs)

        monkeypatch.setattr(process, "find_executable", guard)
        settings = Settings(
            _env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
            gemini_api_key="", openai_api_key="", openai_enabled=False,
            gui_token_file=tmp_path / "gui-token", antigravity_notice_accepted=NOTICE_ID,
            antigravity_kill_switch=str(tmp_path / "antigravity-off"),
            antigravity_lock_file=str(tmp_path / "antigravity-run.lock"),
            gui_claude_home=tmp_path / "claude-store", gui_codex_home=tmp_path / "codex-store",
            gui_copilot_home=tmp_path / "copilot-store", gui_antigravity_home=tmp_path / "agy-store",
            gui_claude_desktop_dir=tmp_path / "claude-desktop",
        )
        self.services = ApplicationServices.create(settings)
        self.fake_cli = Fake(tmp_path / "fake-cli")
        self.fake_agy = FakeAgy(tmp_path / "fake-agy", monkeypatch)
        self.adapters = [
            ClaudeAdapter(command=self.fake_cli.command("claude")),
            CodexExecutorAdapter(command=self.fake_cli.command("codex")),
            CopilotAdapter(self.fake_cli.command("copilot"), session_guard=self.services.executors.session_guard),
            make_adapter(self.fake_agy, tmp_path, notice_accepted=NOTICE_ID,
                         kill_switch=tmp_path / "antigravity-off", lock_path=tmp_path / "antigravity-run.lock"),
        ]
        self.config = copy.deepcopy(self.services.system.catalog.executor_routing)
        self.token = ensure_token(settings.gui_token_file)
        self.auth = {"Authorization": f"Bearer {self.token}"}
        self.client = TestClient(create_app(services=self.services), base_url="http://localhost")
        self.configure(())

    def configure(self, enabled):
        config = copy.deepcopy(self.config)
        for executor_id in EXECUTOR_IDS:
            config["executors"][executor_id]["enabled"] = executor_id in enabled
        registry = ExecutorRegistry(config, self.adapters)
        self.services.system.catalog.executor_routing = config
        self.services.system.catalog.executor_routing_valid = True
        self.services.assignment = AssignmentServices(self.services, registry=registry)


@pytest.fixture
def world(tmp_path, monkeypatch):
    instance = GuiWorld(tmp_path, monkeypatch)
    yield instance
    instance.client.close()
    instance.services.runs.close()


def launch_body(executor_id, **values):
    return {"task": "Summarize the current project.", "executor_id": executor_id, "confirmed": True, **values}


def test_gui_launch_requires_token(world):
    response = world.client.post(GUI_LAUNCH, json=launch_body("claude_cli"))
    assert response.status_code == 401
    assert world.fake_cli.calls() == [] and world.fake_agy.calls() == []


def test_launch_requires_confirmation_and_does_not_create_a_task(world):
    before = world.services.tasks.list_groups()
    response = world.client.post(GUI_LAUNCH, headers=world.auth,
                                 json={"task": "Summarize this.", "executor_id": "claude_cli"})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "confirmation_required"
    assert world.services.tasks.list_groups() == before
    assert world.fake_cli.calls() == []


def test_copilot_without_a_model_is_rejected_before_task_creation(world):
    before = world.services.tasks.list_groups()
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("copilot_cli"))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "model_required"
    assert world.services.tasks.list_groups() == before
    assert world.fake_cli.calls() == []


def test_disabled_agy_is_rejected_with_its_reason(world):
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("antigravity_cli"))
    assert response.status_code == 409
    detail = response.json()["detail"]
    # The service reports a refused launch as invalid_state with the reason in details (services/executors.py).
    assert detail["code"] == "invalid_state"
    assert detail["details"]["reason"] == "executor_disabled"
    assert "disabled" in detail["message"]
    assert world.fake_agy.calls() == []
    # A refused launch leaves no open task behind: the task the route created is cancelled.
    launched = [task for task in world.services.tasks.list_tasks() if task["id"].startswith("gui-executor-")]
    assert len(launched) == 1 and launched[0]["status"] == "cancelled"


def test_agy_below_launch_floor_is_rejected_with_the_quota_reason(world):
    world.configure({"antigravity_cli"})
    world.fake_agy.set(
        usage={"stdout": usage_text(gemini_week=12, gemini_5h=12, other_week=12, other_5h=12, argon=12)},
        run={"stdout": []},
    )
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("antigravity_cli"))
    assert response.status_code == 200
    assert "quota_below_launch_floor" in response.text
    assert world.fake_agy.runs() == []


def test_agy_quota_acceptance_requires_token_and_launches_once(world):
    world.configure({"antigravity_cli"})
    world.fake_agy.set(usage={"stdout": usage_text(gemini_week=8)}, run={"stdout": good_run()})
    body = launch_body("antigravity_cli", accept_quota_warning=True)
    assert world.client.post(GUI_LAUNCH, json=body).status_code == 401
    assert world.fake_agy.calls() == []
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=body)
    assert response.status_code == 200
    assert len(world.fake_agy.runs()) == 1


def test_a_second_agy_launch_is_rejected_while_the_first_is_running(world):
    world.configure({"antigravity_cli"})
    world.fake_agy.set(run={"stdout": good_run(), "sleep": 1.5})
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(world.client.post, GUI_LAUNCH, headers=world.auth,
                            json=launch_body("antigravity_cli"))
        deadline = time.monotonic() + 8
        while not world.fake_agy.runs() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert world.fake_agy.runs(), "the first launch did not reach the fake agy binary"
        second = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("antigravity_cli"))
        assert second.status_code == 409
        assert second.json()["detail"]["details"]["code"] == RUN_IN_PROGRESS
        assert first.result(timeout=30).status_code == 200
    assert len(world.fake_agy.runs()) == 1


def test_confirmed_launch_returns_and_serves_executor_task_status(world):
    world.configure({"claude_cli"})
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli"))
    assert response.status_code == 200, response.text
    body = response.json()
    task_id = body["task_id"]
    assert body["launch"]["executor_id"] == "claude_cli"
    assert body["status"]["task"]["task_id"] == task_id
    assert body["status"]["task"]["sessions"][0]["executor_id"] == "claude_cli"
    assert body["status"]["task"]["sessions"][0]["readable"] is False
    assert body["status"]["latest_result"] == {
        "summary": "Did the work.", "attempt": 1, "ref": f"result://{task_id}/1"}
    assert world.services.tasks.get_task(task_id)["continuity"]["mode"] == "manual"
    assert world.fake_cli.calls("claude")
    status = world.client.get(GUI_LAUNCH + "/" + task_id, headers=world.auth)
    assert status.status_code == 200
    assert status.json()["task"]["task_id"] == task_id
    assert status.json()["latest_result"] == body["status"]["latest_result"]
    assert Path(world.fake_cli.calls("claude")[0]["cwd"]).resolve() == (
        world.services.settings.executor_workdir_root / f"task-{task_id}").resolve()


def test_registered_session_link_becomes_readable_only_after_the_store_has_it(world, tmp_path):
    world.configure({"claude_cli"})
    body = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli")).json()
    task_id = body["task_id"]
    session = body["status"]["task"]["sessions"][0]
    assert session["readable"] is False
    stores = make_stores(tmp_path)
    world.services.settings.gui_claude_home = stores.claude
    run_dir = world.services.settings.executor_workdir_root / f"task-{task_id}"
    write_claude(stores, session["session_id"], cwd=run_dir)
    status = world.client.get(GUI_LAUNCH + "/" + task_id, headers=world.auth)
    assert status.status_code == 200
    assert status.json()["task"]["sessions"][0]["readable"] is True
    opened = world.client.get(f"/gui/api/sessions/claude:{session['session_id']}", headers=world.auth)
    assert opened.status_code == 200


def test_gui_launch_uses_catalog_workdir_outside_viewer_root_without_session_link(world, tmp_path):
    configured = tmp_path / "catalog-workdir"
    configured.mkdir()
    world.config["executors"]["claude_cli"]["workdir"] = str(configured)
    world.configure({"claude_cli"})
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli"))
    assert response.status_code == 200, response.text
    task_id = response.json()["task_id"]
    assert Path(world.fake_cli.calls("claude")[0]["cwd"]).resolve() == configured.resolve()
    assert world.services.executors._known_workdir(task_id, "claude_cli") == configured
    status = response.json()["status"]
    assert status["latest_result"] == {
        "summary": "Did the work.", "attempt": 1, "ref": f"result://{task_id}/1"}
    session = status["task"]["sessions"][0]
    stores = make_stores(tmp_path)
    world.services.settings.gui_claude_home = stores.claude
    write_claude(stores, session["session_id"], cwd=configured)
    refreshed = world.client.get(GUI_LAUNCH + "/" + task_id, headers=world.auth)
    assert refreshed.status_code == 200
    assert refreshed.json()["latest_result"] == status["latest_result"]
    assert refreshed.json()["task"]["sessions"][0]["readable"] is False


def test_agy_exhausted_quota_reports_limit_and_does_not_launch(world):
    world.configure({"antigravity_cli"})
    world.fake_agy.set(
        usage={"stdout": usage_text(gemini_week=0, gemini_5h=0, other_week=0, other_5h=0, argon=0)},
        run={"stdout": []},
    )
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("antigravity_cli"))
    assert response.status_code in {409, 422}, response.text
    assert response.json()["detail"]["details"]["limit"]["code"] == "limit_reached"
    assert world.fake_agy.runs() == []



# -------- GUI5-T26: launches in a registered project folder --------

def register_folder(world, folder: Path) -> str:
    """The folder as the person registers it: through the dialog (a test double), never through a typed path."""
    folder.mkdir(parents=True, exist_ok=True)
    return world.services.project_folders.pick(picker=lambda: str(folder))["folder"]["id"]


def allow_write(world, folder_id: str) -> None:
    asked = world.services.project_folders.request_write_permission(folder_id)
    world.services.user_approvals.decide(asked["approval_id"], "approve")      # the person's decision, as a double
    world.services.project_folders.set_permission(folder_id, "write", approval_id=asked["approval_id"])


def gui_tasks(world) -> list[dict]:
    return [task for task in world.services.tasks.list_tasks() if task["id"].startswith("gui-executor-")]


def test_a_launch_in_a_read_only_project_folder_works_there_with_no_write_scope(world, tmp_path):
    world.configure({"claude_cli"})
    project = tmp_path / "project"
    folder_id = register_folder(world, project)
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", folder_id=folder_id))
    assert response.status_code == 200, response.text
    task_id = response.json()["task_id"]
    task = world.services.tasks.get_task(task_id)
    assert task["continuity"]["mode"] == "manual" and task["continuity"]["folder_id"] == folder_id
    assert task["file_scope"] == []
    assert Path(world.fake_cli.calls("claude")[0]["cwd"]).resolve() == project.resolve()
    assert world.services.executors._known_workdir(task_id, "claude_cli").resolve() == project.resolve()


def test_a_launch_in_a_folder_the_person_let_agents_edit_gets_the_whole_folder_and_skips_codex_git_check(world, tmp_path):
    world.configure({"codex_cli"})
    project = tmp_path / "site"
    folder_id = register_folder(world, project)
    allow_write(world, folder_id)
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("codex_cli", folder_id=folder_id))
    assert response.status_code == 200, response.text
    assert world.services.tasks.get_task(response.json()["task_id"])["file_scope"] == ["."]
    call = world.fake_cli.calls("codex")[0]
    assert Path(call["cwd"]).resolve() == project.resolve()
    assert "--skip-git-repo-check" in call["argv"]                           # friction 12: no .git in the folder
    assert call["argv"][call["argv"].index("--sandbox") + 1] == "workspace-write"


def test_a_folder_launch_against_a_catalog_work_folder_is_refused_before_any_task(world, tmp_path):
    configured = tmp_path / "catalog-workdir"
    configured.mkdir()
    world.config["executors"]["claude_cli"]["workdir"] = str(configured)
    world.configure({"claude_cli"})
    folder_id = register_folder(world, tmp_path / "project")
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", folder_id=folder_id))
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_state" and detail["details"]["reason"] == "workdir_conflict"
    assert world.fake_cli.calls() == [] and gui_tasks(world) == []
    # The same folder as the catalog's is no conflict: the launch works there.
    same = register_folder(world, configured)
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", folder_id=same))
    assert response.status_code == 200, response.text
    assert Path(world.fake_cli.calls("claude")[0]["cwd"]).resolve() == configured.resolve()


def test_a_folder_that_is_gone_unknown_or_now_a_link_launches_nothing(world, tmp_path):
    world.configure({"claude_cli"})
    unknown = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", folder_id="fld-000000000000"))
    assert unknown.status_code == 404, unknown.text
    project = tmp_path / "project"
    folder_id = register_folder(world, project)
    project.rmdir()
    gone = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", folder_id=folder_id))
    assert gone.status_code == 409, gone.text
    assert gone.json()["detail"]["details"]["reason"] == "folder_unavailable"
    if sys.platform == "win32":
        import _winapi

        real = tmp_path / "real"
        real.mkdir()
        _winapi.CreateJunction(str(real), str(project))                   # the same path is now a junction
        linked = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", folder_id=folder_id))
        assert linked.status_code == 409, linked.text
        detail = linked.json()["detail"]
        assert detail["details"]["reason"] == "folder_link_forbidden"
        assert "choose the real folder" in detail["message"]
    assert world.fake_cli.calls() == [] and gui_tasks(world) == []


def test_a_folder_id_is_checked_like_the_other_fields(world):
    world.configure({"claude_cli"})
    for folder_id in ("", "x" * 65, 7):
        response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", folder_id=folder_id))
        assert response.status_code == 422, (folder_id, response.text)
    assert world.fake_cli.calls() == [] and gui_tasks(world) == []

def run_node(script: str) -> Any:
    if not NODE:
        pytest.skip("Node is not installed")
    module = (ROOT / "multiagent" / "gui" / "static" / "js" / "new-session-model.js").as_uri()
    source = f"""
      Object.defineProperty(globalThis, 'navigator', {{value: {{language: 'es-MX'}}, configurable: true}});
      const m = await import({json.dumps(module)});
      {script}
    """
    completed = subprocess.run([NODE, "--input-type=module", "-e", source], capture_output=True, text=True,
                               encoding="utf-8", timeout=60, env={**os.environ, "TZ": "UTC"})
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_node_executor_approval_body_carries_only_the_confirmed_selection():
    body = run_node("""
      console.log(JSON.stringify(m.executorLaunchBody("  Review this code  ", "codex_cli", "gpt-5", "high")));
    """)
    assert body == {"task": "Review this code", "executor_id": "codex_cli", "model": "gpt-5",
                    "effort": "high", "confirmed": True}


def test_node_executor_approval_body_names_the_chosen_project_folder():
    # GUI5-T26: the folder the person chose in «Folder» goes as its id; without one the body is as before.
    bodies = run_node("""
      console.log(JSON.stringify([m.executorLaunchBody("Fix it", "codex_cli", "gpt-5", "", false, "fld-1"),
        m.executorLaunchBody("Fix it", "codex_cli", "gpt-5", "", true, ""),
        m.executorLaunchBody("Fix it", "codex_cli", "gpt-5", "", false, null)]));
    """)
    assert bodies[0] == {"task": "Fix it", "executor_id": "codex_cli", "model": "gpt-5", "effort": None,
                         "confirmed": True, "folder_id": "fld-1"}
    assert "folder_id" not in bodies[1] and bodies[1]["accept_quota_warning"] is True
    assert "folder_id" not in bodies[2]


def test_node_quota_summary_reports_remaining_and_unknown_values():
    lines = run_node("""
      console.log(JSON.stringify(m.quotaRemainingLines({ windows: [
        { group: "Gemini", window: "weekly", used_percent: 72.5, resets_at: "2026-11-20" },
        { group: "Claude", window: "5h", used_percent: null }
      ] })));
    """)
    assert lines == ["Gemini · Semana: 72,5 % usado (queda 27,5 %) · reinicia el 20 nov, 00:00",
                     "Claude · Uso: desconocido"]
