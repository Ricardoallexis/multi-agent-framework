# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SES-T04: explicitly approved GUI executor launches and status tracking."""
from __future__ import annotations

import copy
import json
import os
import re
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
from multiagent.services import ApplicationServices, ServiceError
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


# -------- GUI5-T39a: the page names its launch (launch_ref), so the chat can follow it while the POST is open --------

REF = "0123456789abcdef0123456789abcdef"


def gui_groups(world) -> list[dict]:
    return [group for group in world.services.tasks.list_groups() if group["id"].startswith("GuiExec-")]


def test_a_launch_ref_names_the_task_and_a_used_one_is_refused_with_nothing_new(world):
    world.configure({"claude_cli"})
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", launch_ref=REF))
    assert response.status_code == 200, response.text
    assert response.json()["task_id"] == "gui-executor-" + REF
    assert [group["id"] for group in gui_groups(world)] == ["GuiExec-" + REF]
    before = (len(gui_tasks(world)), len(gui_groups(world)), len(world.fake_cli.calls("claude")))
    again = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", launch_ref=REF))
    assert again.status_code == 409, again.text
    detail = again.json()["detail"]
    assert detail["code"] == "launch_ref_used" and detail["details"]["field"] == "launch_ref"
    assert (len(gui_tasks(world)), len(gui_groups(world)), len(world.fake_cli.calls("claude"))) == before
    # The first task is left as it was: the refused second POST neither cancels nor restarts it.
    assert world.services.tasks.get_task("gui-executor-" + REF)["state"] != "cancelled"
    # A task of that name made elsewhere (another group) is a used name too: no empty group is left behind.
    other = "fedcba9876543210fedcba9876543210"
    world.services.tasks.create_group("Other", "Other", actor="user", authorized=True)
    world.services.tasks.create_task("Other", "gui-executor-" + other, "Task", actor="user")
    taken = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", launch_ref=other))
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "launch_ref_used"
    assert len(gui_groups(world)) == before[1] and len(world.fake_cli.calls("claude")) == before[2]


@pytest.mark.parametrize("ref", ["xyz", "0123456789ABCDEF0123456789ABCDEF", REF[:-1], REF + "0", "g" * 32, " " + REF[1:],
                                 REF[:-1] + "\n", 7, ""])
def test_a_malformed_launch_ref_is_refused_before_anything_is_made(world, ref):
    world.configure({"claude_cli"})
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", launch_ref=ref))
    assert response.status_code == 422, (ref, response.text)
    assert gui_tasks(world) == [] and gui_groups(world) == [] and world.fake_cli.calls() == []


def test_without_a_launch_ref_the_task_id_stays_random(world):
    world.configure({"claude_cli"})
    ids = [world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli")).json()["task_id"]
           for _ in range(2)]
    assert ids[0] != ids[1]
    for task_id in ids:
        assert re.fullmatch(r"gui-executor-[0-9a-f]{32}", task_id), task_id
    # null is the same as leaving it out
    plain = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", launch_ref=None))
    assert plain.status_code == 200 and plain.json()["task_id"] not in ids


def test_a_launch_ref_grants_nothing_the_token_and_the_confirmation_still_decide(world):
    world.configure({"claude_cli"})
    assert world.client.post(GUI_LAUNCH, json=launch_body("claude_cli", launch_ref=REF)).status_code == 401
    unconfirmed = world.client.post(GUI_LAUNCH, headers=world.auth,
                                    json={"task": "Summarize this.", "executor_id": "claude_cli", "launch_ref": REF})
    assert unconfirmed.status_code == 409 and unconfirmed.json()["detail"]["code"] == "confirmation_required"
    assert world.client.get(GUI_LAUNCH + "/gui-executor-" + REF).status_code == 401
    assert gui_tasks(world) == [] and gui_groups(world) == [] and world.fake_cli.calls() == []
    # Refused before any task: the same ref still works for the real launch.
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli", launch_ref=REF))
    assert response.status_code == 200 and response.json()["task_id"] == "gui-executor-" + REF


def test_the_named_task_can_be_read_while_its_launch_post_is_still_open(world):
    # What the chat reads every 4 s: the task exists, runs, and says when its attempt started, before the POST returns.
    world.configure({"antigravity_cli"})
    world.fake_agy.set(run={"stdout": good_run(), "sleep": 1.5})
    url = GUI_LAUNCH + "/gui-executor-" + REF
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(world.client.post, GUI_LAUNCH, headers=world.auth,
                            json=launch_body("antigravity_cli", launch_ref=REF))
        deadline = time.monotonic() + 8
        while not world.fake_agy.runs() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert world.fake_agy.runs(), "the launch did not reach the fake agy binary"
        during = world.client.get(url, headers=world.auth)
        assert not first.done(), "the POST returned before the run ended"
        assert during.status_code == 200, during.text
        task = during.json()["task"]
        assert task["task_id"] == "gui-executor-" + REF and task["state"] == "running"
        assert task["routings"] and task["routings"][-1]["created_at"]
        assert task["attempts"] == []
        finished = first.result(timeout=30)
        assert finished.status_code == 200, finished.text
    after = world.client.get(url, headers=world.auth).json()["task"]
    assert after["state"] != "running" and after["attempts"][-1]["created_at"] >= task["routings"][-1]["created_at"]



# -------- GUI5-T39b: the launch's status brings what the person asked for, so its chat can be opened again --------

def _event_count(world) -> int:
    return len(world.services.tasks.events(after=0, limit=1000))


def test_the_launch_status_brings_the_title_text_app_model_effort_and_folder_of_the_request(world, tmp_path):
    # Criterion 1: what the reopened chat draws (the person's text, its title, the read-only pill) comes from the status.
    world.configure({"codex_cli"})
    folder_id = register_folder(world, tmp_path / "site")
    text = "Revisa el formulario de contacto\nY luego el pie de la página."
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body(
        "codex_cli", task=text, model="gpt-6.1-sol", effort="high", folder_id=folder_id, launch_ref=REF))
    assert response.status_code == 200, response.text
    task_id = "gui-executor-" + REF
    posted = response.json()["status"]["request"]
    before = _event_count(world)
    status = world.client.get(GUI_LAUNCH + "/" + task_id, headers=world.auth)
    assert status.status_code == 200, status.text
    request = status.json()["request"]
    assert request == {"title": "Revisa el formulario de contacto", "objective": text, "executor_id": "codex_cli",
                       "model": "gpt-6.1-sol", "effort": "high", "folder_id": folder_id,
                       "executor_label": None}                                  # EXA-T21c: only a CLI recipe has a name here
    assert posted == request                                                   # the POST's answer brings the same
    routing = status.json()["task"]["routings"][-1]                            # read from the attempt's routing
    assert (routing["executor_id"], routing["model"], routing["effort"]) == ("codex_cli", "gpt-6.1-sol", "high")
    # Read only: reading the status writes no event, so the person's text is never copied into a new one.
    assert _event_count(world) == before
    assert world.client.get(GUI_LAUNCH + "/" + task_id).status_code == 401  # the same token as before


def test_a_launch_with_the_old_fixed_title_gets_a_short_title_from_its_text_and_no_invented_choice(world):
    # Criterion 2: a launch made before GUI5-T31a kept the fixed title; its chat is named by the person's own words.
    ref = "ab" * 16
    group_id, task_id = "GuiExec-" + ref, "gui-executor-" + ref
    world.services.tasks.create_group(group_id, "Single session with executor", actor="user:operator", authorized=True)
    world.services.tasks.create_task(group_id, task_id, "Single session with executor", actor="user:operator",
                                     objective="Revisa el formulario de contacto", continuity={"mode": "manual"})
    before = _event_count(world)
    status = world.client.get(GUI_LAUNCH + "/" + task_id, headers=world.auth)
    assert status.status_code == 200, status.text
    assert status.json()["request"] == {"title": "Revisa el formulario de contacto",
                                        "objective": "Revisa el formulario de contacto",
                                        "executor_id": None, "model": None, "effort": None, "folder_id": None,
                                        "executor_label": None}
    assert _event_count(world) == before
    missing = world.client.get(GUI_LAUNCH + "/gui-executor-" + "cd" * 16, headers=world.auth)
    assert missing.status_code == 404                                          # the reopened chat says «not found»


# --------------------------------------------------------------------------- EXA-T20d: models the catalog does not list

def _model_events(world) -> list[dict]:
    with world.services.tasks.store.db.connect() as conn:
        rows = conn.execute("SELECT ref, task_id, payload_json FROM team_events WHERE type=? ORDER BY seq",
                            ("executor.model_observed",)).fetchall()
    return [{"ref": ref, "task_id": task_id, "payload": json.loads(payload)} for ref, task_id, payload in rows]


def _launch_groups(world) -> list[str]:
    return [group["id"] for group in world.services.tasks.list_groups() if group["id"].startswith("GuiExec-")]


def test_a_person_can_launch_a_model_the_catalog_does_not_list_and_it_is_recorded_as_typed(world):
    world.configure({"copilot_cli"})
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("copilot_cli", model="model-x"))
    assert response.status_code == 200, response.text
    assert response.json()["launch"]["model"] == "model-x"
    assert "model-x" in world.fake_cli.calls("copilot")[0]["argv"]
    typed = [item for item in _model_events(world) if item["payload"]["outcome"] == "typed"]
    assert len(typed) == 1 and typed[0]["ref"] == "copilot_cli" and typed[0]["task_id"] == ""
    assert set(typed[0]["payload"]) == {"executor_id", "model", "version", "outcome", "at"}


def test_the_same_model_named_by_an_agent_or_the_system_is_a_conflict(world):
    world.configure({"copilot_cli"})
    world.services.tasks.create_group("ORQ", "Orchestration", actor="user", authorized=True)
    for number, actor in enumerate(("agent:helper", "system:watcher", "executor:copilot_cli"), start=1):
        world.services.tasks.create_task("ORQ", f"T{number}", f"Task {number}", actor="user", objective="Do it.")
        with pytest.raises(ServiceError) as caught:
            world.services.executors.run_task(f"T{number}", "copilot_cli", "model-x", actor=actor)
        assert caught.value.status == 409 and caught.value.details["reason"] == "model_not_supported"
    assert world.fake_cli.calls("copilot") == [] and _model_events(world) == []


@pytest.mark.parametrize("model", ["two words", "a..b", "x" * 81, "-model", "bad;name", "x" * 129])
def test_a_model_with_a_bad_shape_is_a_422_and_creates_no_group_and_no_task(world, model):
    world.configure({"copilot_cli", "codex_cli"})
    for executor_id in ("copilot_cli", "codex_cli"):
        response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body(executor_id, model=model))
        assert response.status_code == 422, response.text
    assert _launch_groups(world) == [] and gui_tasks(world) == []
    assert world.fake_cli.calls() == [] and _model_events(world) == []


def test_a_typed_name_the_catalog_has_for_another_provider_is_still_rejected_by_privacy(world):
    from multiagent.catalog import ModelSpec
    other = ModelSpec(id="other_vendor", provider="other", model="vendor-other-1", tier="cloud", structured_output=True,
                      web=False, allowed_data_classes=frozenset({"non_sensitive"}), host="provider_hosted",
                      retention={"status": "none", "period_days": None})
    world.services.system.catalog.models = {**world.services.system.catalog.models, "other_vendor": other}
    world.configure({"copilot_cli"})
    response = world.client.post(GUI_LAUNCH, headers=world.auth,
                                 json=launch_body("copilot_cli", model="vendor-other-1"))
    assert response.status_code == 409, response.text
    assert "provider_rejected" in json.dumps(response.json()), response.text
    assert world.fake_cli.calls("copilot") == []
    assert gui_tasks(world) and all(task["state"] == "cancelled" for task in gui_tasks(world))


def test_a_recipe_id_is_unknown_to_the_closed_list_when_no_recipe_has_that_id(world):
    """EXA-T21c: the list is the four apps plus the ids of the recipes the person saved; any other id is still a 422."""
    before = world.services.tasks.list_groups()
    for executor_id in ("recipe_fakeagent", "recipe_", "claude_cli ", "Recipe_fakeagent", "codex_acp"):
        response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body(executor_id))
        assert response.status_code == 422, executor_id
        assert response.json()["detail"]["message"] == "Unknown executor"
    assert world.services.tasks.list_groups() == before and gui_tasks(world) == []
    assert world.fake_cli.calls() == [] and world.fake_agy.calls() == []


def test_an_app_of_the_house_has_no_executor_label_in_its_status_or_its_launch_list(world):
    world.configure({"claude_cli"})
    response = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("claude_cli"))
    assert response.status_code == 200, response.text
    task_id = response.json()["task_id"]
    assert response.json()["status"]["request"]["executor_label"] is None
    listed = world.client.get("/gui/api/executors/launches", headers=world.auth).json()["launches"]
    assert [item["executor_label"] for item in listed if item["task_id"] == task_id] == [None]
