# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""CAR-T01: local project folder registration via native dialog, path threat rules, and human write approval."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import multiagent
from multiagent import cli
from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui import desktop_picker, project_folders_api
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices, ServiceError, user_approvals
from multiagent.services import project_folders as folders_module
from multiagent.services.project_folders import ProjectFolderServices


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    options = dict(
        _env_file=None,
        local_dir=tmp_path / "local",
        worker_enabled=False,
        mock_mode=True,
        gemini_api_key="",
        openai_api_key="",
        openai_enabled=False,
        # The token folder is a framework root: keep it apart from the folders the tests pick under ``tmp_path``.
        gui_token_file=tmp_path / "token" / "gui-token",
    )
    options.update(overrides)
    return Settings(**options)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = _make_settings(tmp_path)
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    app = create_app(services=services)
    app.state.approval_sessions.bootstrap_code = "synthetic-approval-bootstrap"
    clock = [1000.0]
    app.state.approval_sessions.clock = lambda: clock[0]

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    picked: dict[str, str | None] = {"value": str(workspace)}

    def fake_picker() -> str | None:
        return picked["value"]

    app.state.folder_picker = fake_picker
    monkeypatch.setattr(desktop_picker, "folder_picker", fake_picker)

    with TestClient(app, base_url="http://localhost") as client:
        yield SimpleNamespace(
            tmp=tmp_path,
            settings=settings,
            services=services,
            app=app,
            client=client,
            auth={"Authorization": f"Bearer {token}"},
            workspace=workspace,
            picked=picked,
            clock=clock,
        )
    services.runs.close()


def _detail(response) -> dict:
    return response.json()["detail"]


def _human_approve(env_ns, approval_id: str) -> dict:
    sess = env_ns.client.post(
        "/gui/api/approvals/session",
        headers=env_ns.auth,
        json={"code": "synthetic-approval-bootstrap"},
    )
    assert sess.status_code == 200, sess.text
    challenge = env_ns.client.post(f"/gui/api/approvals/{approval_id}/challenge", headers=env_ns.auth, json={})
    assert challenge.status_code == 200, challenge.text
    code = challenge.json()["code"]
    decided = env_ns.client.post(
        f"/gui/api/approvals/{approval_id}/decision",
        headers=env_ns.auth,
        json={"code": code, "decision": "approve"},
    )
    assert decided.status_code == 200, decided.text
    return decided.json()


# -------- native picker, storage, concurrency, strict bodies, non-GUI exclusion --------

def test_pick_registers_atomically_and_supports_cancel_and_recents(env):
    first = env.workspace / "alpha"
    first.mkdir()
    (first / ".git").mkdir()
    second = env.tmp / "other_drive" / "beta"
    second.mkdir(parents=True)

    env.picked["value"] = str(first)
    r1 = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["cancelled"] is False
    f1 = d1["folder"]
    assert f1["id"].startswith("fld-") and len(f1["id"]) == 16
    assert f1["path"] == str(first.resolve())
    assert f1["name"] == "alpha"
    assert f1["permission"] == "read"
    assert f1["available"] is True
    assert f1["unavailable_reason"] is None

    store_file = env.settings.local_dir / "carpetas-proyecto.json"
    assert store_file.is_file()
    assert not list(env.settings.local_dir.glob("*.tmp"))
    saved = json.loads(store_file.read_text(encoding="utf-8"))
    assert saved["schema"] == "maf.project-folders/1"
    entry = saved["folders"][f1["id"]]
    assert set(entry) >= {
        "id", "path", "name", "permission", "office_id", "area_id", "project_name", "mode",
        "created_at", "last_opened_at",
    }

    # Cancellation leaves stored data untouched
    before_text = store_file.read_text(encoding="utf-8")
    env.picked["value"] = None
    cancelled = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert cancelled.status_code == 200
    assert cancelled.json() == {"cancelled": True, "folder": None}
    assert store_file.read_text(encoding="utf-8") == before_text

    # Second folder appears at the top of recents
    env.picked["value"] = str(second)
    r2 = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert r2.status_code == 200, r2.text
    f2 = r2.json()["folder"]
    assert f2["id"] != f1["id"]

    listed = env.client.get("/gui/api/project-folders", headers=env.auth)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["folders"]] == [f2["id"], f1["id"]]

    # Picking an existing folder reuses its id and bumps it to top
    env.picked["value"] = str(first)
    re_picked = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert re_picked.status_code == 200
    assert re_picked.json()["folder"]["id"] == f1["id"]
    listed_again = env.client.get("/gui/api/project-folders", headers=env.auth).json()["folders"]
    assert [item["id"] for item in listed_again] == [f1["id"], f2["id"]]


def test_concurrent_picker_blocks_second_dialog_with_409(env):
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def slow_picker() -> str:
        calls.append(1)
        entered.set()
        release.wait(timeout=5)
        return str(env.workspace)

    env.app.state.folder_picker = slow_picker
    first_result = {}

    def run_first():
        first_result["resp"] = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})

    t = threading.Thread(target=run_first)
    t.start()
    assert entered.wait(timeout=5)
    try:
        second = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
        assert second.status_code == 409, second.text
        assert _detail(second)["details"]["reason"] == "dialog_already_open"
        assert len(calls) == 1
    finally:
        release.set()
        t.join(timeout=5)
    assert first_result["resp"].status_code == 200


@pytest.mark.parametrize("payload", [
    {"path": "C:/some/folder"},
    {"actor": "user:gui"},
    {"path": "/tmp/evil", "actor": "user:gui"},
    {"unknown": True},
])
def test_pick_rejects_any_body_fields_with_422(env, payload):
    calls = []
    env.app.state.folder_picker = lambda: calls.append(1) or str(env.workspace)
    resp = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json=payload)
    assert resp.status_code == 422, resp.text
    assert any(err.get("type") == "extra_forbidden" for err in _detail(resp)["details"]["errors"])
    assert not calls
    assert not (env.settings.local_dir / "carpetas-proyecto.json").exists()


def test_no_create_subfolder_method_or_route(env):
    assert not hasattr(env.services.project_folders, "create_subfolder")
    assert not hasattr(ProjectFolderServices, "create_subfolder")
    assert not hasattr(project_folders_api, "create_subfolder")
    r = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    fid = r.json()["folder"]["id"]
    for path in (
        "/gui/api/project-folders/create_subfolder",
        "/gui/api/project-folders/create-subfolder",
        f"/gui/api/project-folders/{fid}/create_subfolder",
        f"/gui/api/project-folders/{fid}/create-subfolder",
        f"/gui/api/project-folders/{fid}/subfolders",
    ):
        resp = env.client.post(path, headers=env.auth, json={"name": "sub"})
        assert resp.status_code in (404, 405), (path, resp.status_code)


def test_auth_required_and_headless_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = _make_settings(tmp_path)
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    auth = {"Authorization": f"Bearer {token}"}
    app = create_app(services=services)
    # Force non-interactive desktop in default picker (no app.state.folder_picker)
    monkeypatch.setattr(desktop_picker, "_is_interactive_desktop", lambda: False)
    with TestClient(app, base_url="http://localhost") as client:
        for method, path in (
            ("GET", "/gui/api/project-folders"),
            ("POST", "/gui/api/project-folders/pick"),
            ("POST", "/gui/api/project-folders/fld-000000000000/permission/request"),
            ("PATCH", "/gui/api/project-folders/fld-000000000000/permission"),
            ("PATCH", "/gui/api/project-folders/fld-000000000000"),
            ("POST", "/gui/api/project-folders/fld-000000000000/remove"),
        ):
            r = client.request(method, path, json={} if method != "GET" else None)
            assert r.status_code == 401, (method, path, r.status_code)

        headless = client.post("/gui/api/project-folders/pick", headers=auth, json={})
        assert headless.status_code == 409, headless.text
        assert _detail(headless)["details"]["reason"] == "desktop_dialog_unavailable"
        assert not (settings.local_dir / "carpetas-proyecto.json").exists()
    services.runs.close()


def test_pick_folder_uses_the_native_dialog_when_interactive_and_returns_none_on_cancel(monkeypatch):
    # The real COM dialog is never opened in tests: only the call into it and the folder flag are checked.
    seen_titles = []
    monkeypatch.setattr(desktop_picker, "_is_interactive_desktop", lambda: True)
    monkeypatch.setattr(desktop_picker, "_open_windows_folder_dialog", lambda title="Select project folder": (
        seen_titles.append(title) or r"C:\Mock\Selected"
    ))
    assert desktop_picker.pick_folder() == r"C:\Mock\Selected"
    assert seen_titles == ["Select project folder"]
    assert desktop_picker.FOS_PICKFOLDERS == 0x20

    monkeypatch.setattr(desktop_picker, "_open_windows_folder_dialog", lambda title="Select project folder": None)
    assert desktop_picker.pick_folder() is None


def test_native_dialog_runs_on_its_own_thread_and_reraises_its_errors(monkeypatch):
    threads = []

    def fake_sta(title):
        threads.append(threading.current_thread().name)
        return r"C:\Mock\Chosen"

    monkeypatch.setattr(desktop_picker, "_open_windows_folder_dialog_sta", fake_sta)
    assert desktop_picker._open_windows_folder_dialog() == r"C:\Mock\Chosen"
    assert threads == ["win32-folder-picker"]
    assert threading.current_thread().name != "win32-folder-picker"

    def failing(title):
        raise desktop_picker._unavailable()

    monkeypatch.setattr(desktop_picker, "_open_windows_folder_dialog_sta", failing)
    with pytest.raises(ServiceError) as err:
        desktop_picker._open_windows_folder_dialog()
    assert err.value.details["reason"] == "desktop_dialog_unavailable"


def test_excluded_from_cli_public_api_and_mcp(env):
    # Public /api/v1 must expose zero project-folders routes
    for method, path in (
        ("GET", "/api/v1/project-folders"),
        ("POST", "/api/v1/project-folders/pick"),
        ("POST", "/api/v1/project-folders/fld-000000000000/permission/request"),
        ("PATCH", "/api/v1/project-folders/fld-000000000000/permission"),
    ):
        resp = env.client.request(method, path, headers=env.auth, json={} if method != "GET" else None)
        assert resp.status_code == 404, (method, path)

    # CLI must expose zero project-folders subcommands
    parser = cli.build_parser() if hasattr(cli, "build_parser") else None
    if parser is not None:
        subparsers = [action for action in parser._actions if hasattr(action, "choices") and isinstance(action.choices, dict)]
        choices = {name for action in subparsers for name in action.choices}
        assert not any("folder" in name for name in choices), choices
    cli_src = Path(cli.__file__).read_text(encoding="utf-8")
    assert "project-folders" not in cli_src and "project_folders" not in cli_src

    # MCP must expose zero project-folder tools
    mcp_path = Path(multiagent.__file__).resolve().parent / "interop" / "mcp_server.py"
    mcp_src = mcp_path.read_text(encoding="utf-8")
    assert "project_folders" not in mcp_src and "folder_write" not in mcp_src


# -------- context metadata and safe removal --------

def test_context_update_and_remove_without_deleting_files(env):
    target = env.workspace / "client_site"
    target.mkdir()
    marker_file = target / "keep.txt"
    marker_file.write_text("important", encoding="utf-8")
    env.picked["value"] = str(target)
    folder = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={}).json()["folder"]
    fid = folder["id"]

    # Rejects immutable or unknown fields
    for bad in (
        {"path": str(env.workspace)},
        {"permission": "write"},
        {"id": "fld-111111111111"},
        {"actor": "user:gui"},
    ):
        res = env.client.patch(f"/gui/api/project-folders/{fid}", headers=env.auth, json=bad)
        assert res.status_code == 422, (bad, res.text)

    updated = env.client.patch(
        f"/gui/api/project-folders/{fid}",
        headers=env.auth,
        json={"office_id": "office-1", "area_id": "area-1", "project_name": "Acme", "mode": "supervised", "touch": True},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()["folder"]
    assert body["office_id"] == "office-1"
    assert body["area_id"] == "area-1"
    assert body["project_name"] == "Acme"
    assert body["mode"] == "supervised"
    assert body["permission"] == "read"

    removed = env.client.post(f"/gui/api/project-folders/{fid}/remove", headers=env.auth, json={})
    assert removed.status_code == 200, removed.text
    assert removed.json()["removed"] is True
    assert env.client.get("/gui/api/project-folders", headers=env.auth).json()["folders"] == []
    assert marker_file.read_text(encoding="utf-8") == "important"  # files on disk never deleted


# -------- independent human approval for "write" + friction 12 git warning --------

def test_bearer_only_requester_cannot_self_approve_write(env):
    target = env.workspace / "no_git_proj"
    target.mkdir()
    env.picked["value"] = str(target)
    fid = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={}).json()["folder"]["id"]

    req = env.client.post(f"/gui/api/project-folders/{fid}/permission/request", headers=env.auth, json={})
    assert req.status_code == 200, req.text
    data = req.json()
    approval_id = data["approval_id"]
    assert "bootstrap_code" not in data and "code" not in data
    assert "folder_write" in user_approvals.KINDS and "folder_write" in user_approvals.HIDDEN_KINDS
    assert env.client.get("/gui/api/approvals", headers=env.auth).json()["items"] == []  # hidden kind
    # Friction 12: folder without .git exposes own warning code + risk text
    assert any(w["code"] == "no_git_history" for w in data["warnings"])
    assert "git" in data["note"].lower()

    # Bearer-only requester without bootstrap_code/cookie cannot start session, challenge, or decide
    bad_session = env.client.post("/gui/api/approvals/session", headers=env.auth, json={"code": "wrong"})
    assert bad_session.status_code == 409
    assert _detail(bad_session)["details"]["reason"] == "approval_session_unavailable"

    no_cookie_challenge = env.client.post(f"/gui/api/approvals/{approval_id}/challenge", headers=env.auth, json={})
    assert no_cookie_challenge.status_code == 409
    assert _detail(no_cookie_challenge)["details"]["reason"] == "user_click_required"

    no_cookie_decision = env.client.post(
        f"/gui/api/approvals/{approval_id}/decision",
        headers=env.auth,
        json={"code": "fake", "decision": "approve"},
    )
    assert no_cookie_decision.status_code == 409
    assert _detail(no_cookie_decision)["details"]["reason"] == "user_click_required"

    # Consuming a pending approval fails closed and keeps read-only
    consume_pending = env.client.patch(
        f"/gui/api/project-folders/{fid}/permission",
        headers=env.auth,
        json={"permission": "write", "approval_id": approval_id},
    )
    assert consume_pending.status_code == 409
    assert env.client.get("/gui/api/project-folders", headers=env.auth).json()["folders"][0]["permission"] == "read"


def test_write_approval_validates_folder_sha_single_use_and_allows_downgrade(env):
    dir_a = env.workspace / "proj_a"
    dir_a.mkdir()
    (dir_a / ".git").mkdir()
    dir_b = env.workspace / "proj_b"
    dir_b.mkdir()

    env.picked["value"] = str(dir_a)
    fid_a = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={}).json()["folder"]["id"]
    env.picked["value"] = str(dir_b)
    fid_b = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={}).json()["folder"]["id"]

    req_a = env.client.post(f"/gui/api/project-folders/{fid_a}/permission/request", headers=env.auth, json={}).json()
    assert not any(w["code"] == "no_git_history" for w in req_a["warnings"])
    req_b = env.client.post(f"/gui/api/project-folders/{fid_b}/permission/request", headers=env.auth, json={}).json()

    # Complete human approval for A
    _human_approve(env, req_a["approval_id"])

    # Cannot use A's approval for B (destination mismatch)
    wrong_folder = env.client.patch(
        f"/gui/api/project-folders/{fid_b}/permission",
        headers=env.auth,
        json={"permission": "write", "approval_id": req_a["approval_id"]},
    )
    assert wrong_folder.status_code == 409

    # Altered sha256 approval fails closed
    wrong_sha = env.services.user_approvals.request(
        kind="folder_write",
        destination=f"folder:{fid_b}",
        location={"source": "project_folder", "folder_id": fid_b, "permission": "write"},
        sha256="0" * 64,
    )
    env.services.user_approvals.decide(wrong_sha["id"], "approve")
    bad_sha_resp = env.client.patch(
        f"/gui/api/project-folders/{fid_b}/permission",
        headers=env.auth,
        json={"permission": "write", "approval_id": wrong_sha["id"]},
    )
    assert bad_sha_resp.status_code == 409

    # Body with actor or path is rejected with 422
    extra = env.client.patch(
        f"/gui/api/project-folders/{fid_a}/permission",
        headers=env.auth,
        json={"permission": "write", "approval_id": req_a["approval_id"], "actor": "user:gui"},
    )
    assert extra.status_code == 422

    # Valid consumption elevates A to write; second attempt fails (single-use)
    ok = env.client.patch(
        f"/gui/api/project-folders/{fid_a}/permission",
        headers=env.auth,
        json={"permission": "write", "approval_id": req_a["approval_id"]},
    )
    assert ok.status_code == 200 and ok.json()["folder"]["permission"] == "write"

    reused = env.client.patch(
        f"/gui/api/project-folders/{fid_a}/permission",
        headers=env.auth,
        json={"permission": "write", "approval_id": req_a["approval_id"]},
    )
    assert reused.status_code == 409

    # Downgrading back to read needs no approval
    downgraded = env.client.patch(
        f"/gui/api/project-folders/{fid_a}/permission",
        headers=env.auth,
        json={"permission": "read"},
    )
    assert downgraded.status_code == 200 and downgraded.json()["folder"]["permission"] == "read"

    # Rejected approval cannot elevate B
    c_b = env.client.post(f"/gui/api/approvals/{req_b['approval_id']}/challenge", headers=env.auth, json={}).json()["code"]
    env.client.post(
        f"/gui/api/approvals/{req_b['approval_id']}/decision",
        headers=env.auth,
        json={"code": c_b, "decision": "reject"},
    )
    rejected_use = env.client.patch(
        f"/gui/api/project-folders/{fid_b}/permission",
        headers=env.auth,
        json={"permission": "write", "approval_id": req_b["approval_id"]},
    )
    assert rejected_use.status_code == 409


def _permission_to_read(env_ns, folder_id: str) -> dict:
    answer = env_ns.client.patch(f"/gui/api/project-folders/{folder_id}/permission", headers=env_ns.auth,
                                 json={"permission": "read"})
    assert answer.status_code == 200 and answer.json()["folder"]["permission"] == "read", answer.text
    return answer.json()


def test_going_back_to_read_only_names_the_jobs_that_may_keep_editing_and_stops_none(env, monkeypatch):
    folders = []
    for name in ("shop", "blog"):
        target = env.workspace / name
        target.mkdir()
        env.picked["value"] = str(target)
        picked = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
        folders.append(picked.json()["folder"]["id"])
    shop, blog = folders
    tasks = env.services.tasks
    tasks.create_group("WORK", "Work", actor="user", authorized=True)
    for task_id, title, folder_id, scope, begun in (
            ("W1", "Fix the page", shop, ["one"], True), ("W2", "Tidy the notes", shop, ["two"], True),
            ("R1", "Read the page", shop, [], True),                  # it only reads: it cannot edit
            ("W3", "Not started", shop, ["three"], False),            # its attempt will find the folder read only
            ("W4", "Another folder", blog, ["four"], True), ("W5", "No folder", None, ["five"], True)):
        tasks.create_task("WORK", task_id, title, actor="user", file_scope=scope,
                          continuity={"mode": "manual", **({"folder_id": folder_id} if folder_id else {})})
        for action in ("claim", "start") if begun else ():
            tasks.transition(task_id, action, actor="executor:codex_cli")
    said = _permission_to_read(env, shop)
    assert said["running_jobs"] == [{"task_id": "W1", "title": "Fix the page"}, {"task_id": "W2", "title": "Tidy the notes"}]
    assert [tasks.get_task(task_id)["status"] for task_id in ("W1", "W2")] == ["running", "running"]
    tasks.transition("W1", "submit", actor="executor:codex_cli")
    assert [job["task_id"] for job in _permission_to_read(env, shop)["running_jobs"]] == ["W2"]
    assert [job["task_id"] for job in _permission_to_read(env, blog)["running_jobs"]] == ["W4"]

    def unreadable(**_):
        raise OSError("the store cannot be read")
    monkeypatch.setattr(tasks, "list_tasks", unreadable)
    assert _permission_to_read(env, shop)["running_jobs"] is None     # not known is not «none»; the change was saved


# -------- framework, package, and sibling worktree folders: registered with a warning, never refused --------

def _pick(env_ns, target) -> dict:
    env_ns.picked["value"] = str(target)
    resp = env_ns.client.post("/gui/api/project-folders/pick", headers=env_ns.auth, json={})
    assert resp.status_code == 200, (target, resp.text)
    return resp.json()["folder"]


def _codes(folder: dict) -> set[str]:
    return {w["code"] for w in folder["warnings"]}


FRAMEWORK_CODES = {"framework_folder", "contains_framework"}
RISK = ("An agent with write access here can change the framework, its data or the GUI token. "
        "If you only need one project, register that folder instead.")


def test_framework_folders_and_sibling_worktrees_register_with_a_warning(env, monkeypatch):
    # framework checkout (package root) and data roots
    pkg_root = Path(multiagent.__file__).resolve().parents[1]
    bundle_dir = env.tmp / "custom_bundle"
    bundle_dir.mkdir()
    env.services.register_bundle("sample_bundle", bundle_dir)

    tools_root = env.tmp / "file_tools"
    tools_root.mkdir()
    env.services.settings.file_tools_root = tools_root
    for d in (
        env.settings.local_dir,
        env.settings.data_dir,
        env.settings.executor_workdir_root,
        env.settings.runs_dir,
        env.settings.assets_dir,
        env.settings.data_dir / "installed",
    ):
        d.mkdir(parents=True, exist_ok=True)

    framework_targets = [
        pkg_root,
        env.settings.local_dir,
        env.settings.data_dir,
        tools_root,
        env.settings.executor_workdir_root,
        env.settings.runs_dir,
        env.settings.assets_dir,
        env.settings.data_dir / "installed",
        bundle_dir,
        bundle_dir / "inner",
    ]
    (bundle_dir / "inner").mkdir()
    for target in framework_targets:
        folder = _pick(env, target)
        assert folder["available"] is True and folder["permission"] == "read", target
        assert "framework_folder" in _codes(folder), (target, folder["warnings"])

    # Simulated main checkout + sibling worktree detected purely from .git/commondir without git subprocess
    main_repo = env.tmp / "main_repo"
    (main_repo / ".git" / "worktrees" / "wt-self").mkdir(parents=True)
    (main_repo / ".git" / "worktrees" / "wt-self" / "commondir").write_text("../..\n", encoding="utf-8")
    wt_self = main_repo / ".local" / "worktrees" / "wt-self"
    wt_self.mkdir(parents=True)
    (wt_self / ".git").write_text(f"gitdir: {main_repo / '.git' / 'worktrees' / 'wt-self'}\n", encoding="utf-8")
    wt_sibling = main_repo / ".local" / "worktrees" / "wt-other"
    wt_sibling.mkdir(parents=True)

    monkeypatch.setattr(folders_module, "_framework_checkout", lambda: wt_self)
    monkeypatch.setattr(
        subprocess, "run",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("git subprocess must never run")),
    )
    for target in (main_repo, wt_self, wt_sibling, main_repo / ".git"):
        assert "framework_folder" in _codes(_pick(env, target)), target


def test_sibling_worktree_outside_local_worktrees_warns_from_the_main_checkout(env, monkeypatch):
    # The framework runs from the main checkout (``.git`` is a folder): its worktrees elsewhere are still framework copies.
    main_repo = env.tmp / "main_checkout"
    far_worktree = env.tmp / "elsewhere" / "wt-far"
    far_worktree.mkdir(parents=True)
    meta = main_repo / ".git" / "worktrees" / "wt-far"
    meta.mkdir(parents=True)
    (meta / "gitdir").write_text(f"{far_worktree / '.git'}\n", encoding="utf-8")
    (far_worktree / ".git").write_text(f"gitdir: {meta}\n", encoding="utf-8")
    monkeypatch.setattr(folders_module, "_framework_checkout", lambda: main_repo)

    assert "framework_folder" in _codes(_pick(env, far_worktree))


def test_launch_folder_unrelated_to_the_framework_does_not_mark_its_subfolders(env, monkeypatch):
    # Starting the GUI from the home folder must not turn the whole home into a framework folder.
    home = env.tmp / "home"
    project = home / "project"
    project.mkdir(parents=True)
    monkeypatch.setattr(Path, "cwd", staticmethod(lambda: home))

    folder = _pick(env, project)
    assert folder["available"] is True
    assert not _codes(folder) & FRAMEWORK_CODES, folder["warnings"]


def _overlap(env_ns, path, resolved=None):
    result = env_ns.services.project_folders._framework_overlap(str(path), resolved)
    return result.inside, result.contains


def test_framework_overlap_classifier_sees_inside_and_containing_folders(env, monkeypatch):
    desktop = env.tmp / "desktop"
    checkout = desktop / "framework-checkout"
    (checkout / "src").mkdir(parents=True)
    sibling = desktop / "client-project"
    sibling.mkdir()
    home = env.tmp / "token_home"
    (home / ".multiagent").mkdir(parents=True)
    monkeypatch.setattr(folders_module, "_framework_checkout", lambda: checkout)
    env.services.settings.gui_token_file = home / ".multiagent" / "gui-token"

    # (is or is inside a framework root, holds a framework root) for each candidate folder.
    assert _overlap(env, checkout) == (True, False)
    assert _overlap(env, checkout / "src") == (True, False)
    assert _overlap(env, home / ".multiagent") == (True, False)  # the GUI token folder
    assert _overlap(env, desktop) == (False, True)  # the Desktop holding the checkout
    assert _overlap(env, home) == (False, True)  # the home holding the token folder
    assert _overlap(env, env.tmp) == (False, True)  # holds local_dir and the home
    assert _overlap(env, Path(env.tmp.anchor)) == (False, True)  # the drive root
    assert _overlap(env, sibling) == (False, False)
    assert _overlap(env, env.workspace) == (False, False)
    # Case and trailing separators do not hide an overlap.
    if os.name == "nt":
        assert _overlap(env, str(desktop).upper() + "\\") == (False, True)
        assert _overlap(env, str(checkout).upper() + "\\") == (True, False)
    # A resolved form is checked as well as the raw one (e.g. a short 8.3 name or a mapped drive).
    alias = env.workspace / "alias"
    alias.mkdir()
    assert _overlap(env, alias, desktop) == (False, True)
    assert _overlap(env, alias, checkout / "src") == (True, False)


def test_framework_overlap_classifier_resolves_the_candidate_and_the_roots(env, monkeypatch):
    real_home = env.tmp / "real_home"
    (real_home / ".multiagent").mkdir(parents=True)
    alias_home = env.tmp / "alias_home"  # the token file was given through another name for the same folder
    alias = env.workspace / "alias_of_real_home"
    alias.mkdir()
    real_resolve = Path.resolve

    def fake_resolve(self, strict=False):
        text = os.path.normcase(os.path.normpath(str(self)))
        for source, target in ((alias, real_home), (alias_home, real_home)):
            prefix = os.path.normcase(os.path.normpath(str(source)))
            if text == prefix or text.startswith(prefix + os.sep):
                return Path(str(target) + str(self)[len(str(source)):])
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    env.services.settings.gui_token_file = alias_home / ".multiagent" / "gui-token"
    # Only the resolved form of the token folder is inside real_home; only the resolved candidate is real_home.
    assert _overlap(env, real_home) == (False, True)
    assert _overlap(env, alias) == (False, True)
    assert _overlap(env, real_home / ".multiagent") == (True, False)


def test_device_namespace_prefixes_do_not_hide_a_framework_root():
    within = folders_module._is_within_path
    assert within(r"\\?\C:\fw\data", "C:\\")
    assert within(r"\\?\C:\FW\data" + "\\", r"c:\fw")
    assert within(r"\\.\C:\fw\data", r"C:\fw")
    assert within(r"C:\fw\data", r"\\?\c:\FW")
    assert within(r"\\?\UNC\server\share\fw", r"\\server\share")
    assert within(r"\\server\share\fw", r"\\?\UNC\SERVER\share")
    assert not within(r"\\?\Volume{00000000-0000-0000-0000-000000000000}\fw", "C:\\")


@pytest.mark.skipif(os.name != "nt", reason="device namespace paths exist only on Windows")
def test_a_framework_root_spelled_with_a_device_prefix_still_marks_the_folders(env):
    holder = env.workspace / "holder"
    tools = holder / "tools"
    tools.mkdir(parents=True)
    env.services.settings.file_tools_root = Path("\\\\?\\" + str(tools))  # resolve() keeps the prefix
    assert "contains_framework" in _codes(_pick(env, holder))
    assert "framework_folder" in _codes(_pick(env, tools))


def _short_name(path: Path) -> str | None:
    import ctypes

    buf = ctypes.create_unicode_buffer(1024)
    if not ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf)) or buf.value == str(path):
        return None
    return buf.value


@pytest.mark.skipif(os.name != "nt", reason="8.3 short names exist only on Windows")
def test_short_8dot3_names_of_a_framework_root_still_carry_the_warnings(env):
    holder = env.workspace / "holder-with-a-long-name"
    tools = holder / "framework-tools-with-a-long-name"
    tools.mkdir(parents=True)
    env.services.settings.file_tools_root = tools
    short_tools, short_holder = _short_name(tools), _short_name(holder)
    if short_tools is None or short_holder is None:
        pytest.skip("8.3 short names are off on this volume")
    assert "framework_folder" in _codes(_pick(env, short_tools))
    assert "contains_framework" in _codes(_pick(env, short_holder))


def test_folder_that_contains_the_framework_or_its_data_registers_with_a_warning(env, monkeypatch):
    desktop = env.tmp / "desktop"
    checkout = desktop / "framework-checkout"
    checkout.mkdir(parents=True)
    monkeypatch.setattr(folders_module, "_framework_checkout", lambda: checkout)

    # The desktop holding the checkout, the folder holding local_dir and the token folder, and the drive root.
    for target in (desktop, env.tmp, Path(env.tmp.anchor)):
        folder = _pick(env, target)
        assert folder["available"] is True and folder["permission"] == "read", target
        assert "contains_framework" in _codes(folder), (target, folder["warnings"])
        assert "framework_folder" not in _codes(folder), target

    # A folder next to the checkout on the same desktop carries neither warning.
    sibling = desktop / "client-project"
    sibling.mkdir()
    assert not _codes(_pick(env, sibling)) & FRAMEWORK_CODES


def test_folder_that_contains_the_framework_only_once_resolved_still_warns(env, monkeypatch):
    desktop = env.tmp / "desktop"
    checkout = desktop / "framework-checkout"
    checkout.mkdir(parents=True)
    alias = env.workspace / "alias_of_desktop"  # e.g. a short 8.3 name or a mapped drive for the same folder
    alias.mkdir()
    monkeypatch.setattr(folders_module, "_framework_checkout", lambda: checkout)
    real_resolve = Path.resolve

    def fake_resolve(self, strict=False):
        if os.path.normcase(os.path.normpath(str(self))) == os.path.normcase(os.path.normpath(str(alias))):
            return desktop
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    assert "contains_framework" in _codes(_pick(env, alias))


def test_gui_token_folder_is_a_framework_root_and_its_home_contains_it(env):
    # The fixture's own token folder is a framework root.
    assert "framework_folder" in _codes(_pick(env, env.settings.gui_token_file.parent))

    # Default layout: <home>/.multiagent/gui-token marks .multiagent as framework and the home as containing it.
    home = env.tmp / "token_home"
    token_dir = home / ".multiagent"
    (token_dir / "inner").mkdir(parents=True)
    (home / "project").mkdir()
    env.services.settings.gui_token_file = token_dir / "gui-token"
    assert "framework_folder" in _codes(_pick(env, token_dir))
    assert "framework_folder" in _codes(_pick(env, token_dir / "inner"))
    home_codes = _codes(_pick(env, home))
    assert "contains_framework" in home_codes and "framework_folder" not in home_codes
    assert not _codes(_pick(env, home / "project")) & FRAMEWORK_CODES


def test_write_on_a_framework_folder_stays_human_only_and_states_the_risk(env):
    plain = env.workspace / "plain"
    plain.mkdir()
    holder = env.workspace / "holder"
    holder.mkdir()
    plain_id = _pick(env, plain)["id"]
    holder_id = _pick(env, holder)["id"]
    env.services.settings.file_tools_root = holder / "tools"  # a framework root now lives inside ``holder``

    listed = {item["id"]: item for item in env.client.get("/gui/api/project-folders", headers=env.auth).json()["folders"]}
    assert listed[holder_id]["available"] is True
    assert "contains_framework" in _codes(listed[holder_id])
    assert not _codes(listed[plain_id]) & FRAMEWORK_CODES
    assert "contains_framework" in _codes(env.services.project_folders.resolve_for_launch(holder_id))

    plain_req = env.client.post(f"/gui/api/project-folders/{plain_id}/permission/request", headers=env.auth, json={})
    assert plain_req.status_code == 200 and RISK not in plain_req.json()["note"]
    assert "risk" not in env.services.user_approvals.peek(plain_req.json()["approval_id"])["location"]

    req = env.client.post(f"/gui/api/project-folders/{holder_id}/permission/request", headers=env.auth, json={})
    assert req.status_code == 200, req.text
    data = req.json()
    assert data["note"].count(RISK) == 1
    assert "contains_framework" in {w["code"] for w in data["warnings"]}
    approval = env.services.user_approvals.peek(data["approval_id"])
    assert approval["kind"] == "folder_write" and approval["location"]["risk"] == RISK

    # Still human-only: a pending approval cannot elevate the folder.
    pending = env.client.patch(f"/gui/api/project-folders/{holder_id}/permission", headers=env.auth,
                               json={"permission": "write", "approval_id": data["approval_id"]})
    assert pending.status_code == 409
    _human_approve(env, data["approval_id"])
    ok = env.client.patch(f"/gui/api/project-folders/{holder_id}/permission", headers=env.auth,
                          json={"permission": "write", "approval_id": data["approval_id"]})
    assert ok.status_code == 200 and ok.json()["folder"]["permission"] == "write"


def test_an_approval_given_before_the_framework_risk_cannot_be_spent_after_it(env):
    grows = env.workspace / "grows"
    grows.mkdir()
    fid = _pick(env, grows)["id"]
    req = env.client.post(f"/gui/api/project-folders/{fid}/permission/request", headers=env.auth, json={}).json()
    assert RISK not in req["note"]
    _human_approve(env, req["approval_id"])

    env.services.settings.file_tools_root = grows / "tools"  # the risk appears after the person approved
    late = env.client.patch(f"/gui/api/project-folders/{fid}/permission", headers=env.auth,
                            json={"permission": "write", "approval_id": req["approval_id"]})
    assert late.status_code == 409, late.text
    assert _detail(late)["details"]["reason"] == "person_required"
    assert env.services.project_folders.get(fid)["permission"] == "read"

    again = env.client.post(f"/gui/api/project-folders/{fid}/permission/request", headers=env.auth, json={}).json()
    assert again["approval_id"] != req["approval_id"] and RISK in again["note"]


def test_list_and_launch_check_the_framework_folders_once_per_call(env, monkeypatch):
    for name in ("one", "two", "three"):
        target = env.workspace / name
        target.mkdir()
        env.picked["value"] = str(target)
        assert env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={}).status_code == 200
    folders = env.services.project_folders
    calls = []
    real_forms = ProjectFolderServices._framework_forms
    monkeypatch.setattr(ProjectFolderServices, "_framework_forms", lambda self: calls.append(1) or real_forms(self))

    listed = folders.list()
    assert len(listed) == 3 and len(calls) == 1
    calls.clear()
    assert folders.resolve_for_launch(listed[0]["id"])["available"] is True
    assert len(calls) == 1


# -------- symlinks & NTFS junctions BEFORE resolve(), cloud placeholders allowed --------

def test_symlinks_and_junctions_rejected_before_resolve(env, monkeypatch):
    parent = env.workspace / "links_parent"
    parent.mkdir()
    real_outside = env.tmp / "real_outside"
    real_outside.mkdir()
    link_dir = parent / "junction_dir"
    sub = link_dir / "sub"

    real_lstat = os.lstat
    link_dir.mkdir()
    (link_dir / "sub").mkdir()

    # Simulate parent/junction_dir having IO_REPARSE_TAG_MOUNT_POINT (0xA0000003) before resolve()
    def fake_lstat(path, *args, **kwargs):
        if os.path.normcase(os.path.normpath(str(path))) == os.path.normcase(os.path.normpath(str(link_dir))):
            return SimpleNamespace(
                st_mode=stat.S_IFDIR | 0o755,
                st_reparse_tag=0xA0000003,
            )
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", fake_lstat)
    env.picked["value"] = str(sub)
    resp = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert resp.status_code == 409, resp.text
    assert _detail(resp)["details"]["reason"] == "folder_link_forbidden"

    # Case 1b: junction pointing INSIDE the framework is also blocked with folder_link_forbidden before resolve()
    fw_sub = Path(multiagent.__file__).resolve().parent
    fw_junction = parent / "fw_junction"
    fw_junction.mkdir()
    fw_nested = fw_junction / "services"
    fw_nested.mkdir()

    def fake_lstat_fw(path, *args, **kwargs):
        norm = os.path.normcase(os.path.normpath(str(path)))
        if norm == os.path.normcase(os.path.normpath(str(fw_junction))):
            return SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_reparse_tag=0xA000000C)  # IO_REPARSE_TAG_SYMLINK
        return real_lstat(path, *args, **kwargs)

    real_resolve = Path.resolve
    monkeypatch.setattr(os, "lstat", fake_lstat_fw)
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: (
        fw_sub if os.path.normcase(os.path.normpath(str(self))) == os.path.normcase(os.path.normpath(str(fw_nested)))
        else real_resolve(self, strict=strict)
    ))
    env.picked["value"] = str(fw_nested)
    resp_fw = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert resp_fw.status_code == 409, resp_fw.text
    assert _detail(resp_fw)["details"]["reason"] == "folder_link_forbidden"

    # Case 2: real symlink if the OS permits creating one without elevation
    monkeypatch.undo()
    sym = parent / "sym_dir"
    try:
        os.symlink(real_outside, sym, target_is_directory=True)
    except (OSError, NotImplementedError):
        sym = None
    if sym is not None:
        env.picked["value"] = str(sym / "sub")
        resp2 = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
        assert resp2.status_code == 409
        assert _detail(resp2)["details"]["reason"] == "folder_link_forbidden"


@pytest.mark.skipif(os.name != "nt", reason="NTFS junctions exist only on Windows")
def test_real_ntfs_junction_in_a_parent_is_refused_before_resolve(env):
    import _winapi

    target = env.tmp / "junction_target"
    (target / "inner").mkdir(parents=True)
    link = env.workspace / "junction_link"
    _winapi.CreateJunction(str(target), str(link))

    env.picked["value"] = str(link / "inner")
    resp = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert resp.status_code == 409, resp.text
    assert _detail(resp)["details"]["reason"] == "folder_link_forbidden"

    env.picked["value"] = str(target / "inner")
    direct = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert direct.status_code == 200, direct.text


def test_cloud_reparse_placeholders_are_allowed(env, monkeypatch):
    cloud_dir = env.workspace / "OneDrive" / "project_cloud"
    cloud_dir.mkdir(parents=True)
    real_lstat = os.lstat

    def fake_lstat(path, *args, **kwargs):
        st = real_lstat(path, *args, **kwargs)
        if os.path.normcase(os.path.normpath(str(path))) == os.path.normcase(os.path.normpath(str(cloud_dir))):
            return SimpleNamespace(st_mode=st.st_mode, st_reparse_tag=0x9000101A)  # IO_REPARSE_TAG_CLOUD_1
        return st

    monkeypatch.setattr(os, "lstat", fake_lstat)
    env.picked["value"] = str(cloud_dir)
    resp = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert resp.status_code == 200, resp.text
    folder = resp.json()["folder"]
    assert folder["available"] is True
    assert any(w["code"] == "cloud_synced" for w in folder["warnings"])


# -------- relative paths, UNC paths, removable drives and letter changes --------

@pytest.mark.parametrize("bad_path", ["relativa", r"\raiz", r"C:rel", "", "   ", r"C:\valid\..\escape"])
def test_relative_and_invalid_paths_rejected_with_422(env, bad_path):
    env.picked["value"] = bad_path
    resp = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert resp.status_code == 422, (bad_path, resp.text)
    assert _detail(resp)["details"]["reason"] == "folder_invalid"


def test_unc_paths_supported_wide_root_and_unreachable_becomes_unavailable(env, monkeypatch):
    # Simulate UNC paths cleanly without real network shares
    unc_sub = r"\\servidor\recurso\sub"
    unc_root = r"\\servidor\recurso"
    reachable = {unc_sub: True, unc_root: True}

    real_isdir = os.path.isdir
    real_path_is_dir = Path.is_dir
    real_path_exists = Path.exists
    real_lstat = os.lstat
    real_resolve = Path.resolve

    def _norm(p) -> str:
        s = str(p)
        return s.rstrip("\\") if s.startswith("\\\\") else s

    monkeypatch.setattr(os.path, "isdir", lambda p: reachable.get(_norm(p), real_isdir(p)))

    def fake_lstat(path, *args, **kwargs):
        s = _norm(path)
        if s in reachable:
            if not reachable[s]:
                raise OSError(53, "Network path not found", s)
            return SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_reparse_tag=0)
        return real_lstat(path, *args, **kwargs)

    def fake_resolve(self, strict=False):
        s = _norm(self)
        if s in reachable:
            if strict and not reachable[s]:
                raise OSError(53, "Network path not found", s)
            return self
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(os, "lstat", fake_lstat)
    monkeypatch.setattr(Path, "resolve", fake_resolve)
    monkeypatch.setattr(Path, "is_dir", lambda self: reachable[_norm(self)] if _norm(self) in reachable else real_path_is_dir(self))
    monkeypatch.setattr(Path, "exists", lambda self: reachable[_norm(self)] if _norm(self) in reachable else real_path_exists(self))
    if os.name != "nt":
        monkeypatch.setattr(Path, "is_absolute", lambda self: str(self).startswith("\\\\") or os.path.isabs(self))

    # Subfolder under UNC share -> valid, not wide_folder
    env.picked["value"] = unc_sub
    r_sub = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert r_sub.status_code == 200, r_sub.text
    f_sub = r_sub.json()["folder"]
    assert f_sub["available"] is True
    assert not any(w["code"] == "wide_folder" for w in f_sub["warnings"])

    # UNC share root -> valid, marked wide_folder
    env.picked["value"] = unc_root
    r_root = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert r_root.status_code == 200, r_root.text
    f_root = r_root.json()["folder"]
    assert any(w["code"] == "wide_folder" for w in f_root["warnings"])

    # Unreachable UNC -> list() returns available=False without deleting the entry
    reachable[unc_sub] = False
    listed = env.client.get("/gui/api/project-folders", headers=env.auth).json()["folders"]
    by_id = {item["id"]: item for item in listed}
    assert f_sub["id"] in by_id
    assert by_id[f_sub["id"]]["available"] is False
    assert by_id[f_sub["id"]]["unavailable_reason"] == "drive_or_folder_missing"


def test_removable_drive_disconnect_letter_change_and_reuse_never_remaps(env):
    drive_e = env.tmp / "drives" / "E" / "Proyecto"
    drive_f = env.tmp / "drives" / "F" / "Proyecto"
    drive_e.mkdir(parents=True)
    drive_f.mkdir(parents=True)

    env.picked["value"] = str(drive_e)
    picked = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={}).json()["folder"]
    fid, stored_path = picked["id"], picked["path"]
    assert env.services.project_folders.resolve_for_launch(fid)["id"] == fid

    # Disconnected / mounted at F:\Proyecto instead of E:\Proyecto -> NEVER remaps to F
    drive_e.rmdir()
    listed = env.client.get("/gui/api/project-folders", headers=env.auth).json()["folders"]
    assert len(listed) == 1
    assert listed[0]["id"] == fid
    assert listed[0]["available"] is False
    assert listed[0]["unavailable_reason"] == "drive_or_folder_missing"
    assert listed[0]["path"] == stored_path != str(drive_f.resolve())
    saved = json.loads((env.settings.local_dir / "carpetas-proyecto.json").read_text(encoding="utf-8"))
    assert saved["folders"][fid]["path"] == stored_path
    with pytest.raises(ServiceError) as err:
        env.services.project_folders.resolve_for_launch(fid)
    assert err.value.status == 409
    assert err.value.details["reason"] == "folder_unavailable"

    # Drive E reused with different content (E:\OtroProyecto) -> E:\Proyecto stays unavailable
    other_e = env.tmp / "drives" / "E" / "OtroProyecto"
    other_e.mkdir(parents=True)
    listed2 = env.client.get("/gui/api/project-folders", headers=env.auth).json()["folders"]
    assert listed2[0]["available"] is False
    assert listed2[0]["unavailable_reason"] == "drive_or_folder_missing"

    # Live revalidation fails closed if a registered folder later becomes a link/junction
    live_dir = env.workspace / "becomes_link"
    live_dir.mkdir()
    env.picked["value"] = str(live_dir)
    live_fid = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={}).json()["folder"]["id"]
    real_lstat = os.lstat
    env.services.project_folders.resolve_for_launch(live_fid)
    try:
        os.lstat = lambda p, *a, **kw: (
            SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_reparse_tag=0xA0000003)
            if os.path.normcase(os.path.normpath(str(p))) == os.path.normcase(os.path.normpath(str(live_dir)))
            else real_lstat(p, *a, **kw)
        )
        with pytest.raises(ServiceError) as link_err:
            env.services.project_folders.resolve_for_launch(live_fid)
        assert link_err.value.status == 409
        assert link_err.value.details["reason"] == "folder_link_forbidden"
    finally:
        os.lstat = real_lstat


# -------- complete parametrized warning matrix --------

@pytest.mark.parametrize("case", [
    "drive_root",
    "unc_root",
    "home",
    "desktop_en",
    "desktop_es",
    "documents_en",
    "documents_es",
    "downloads_en",
    "downloads_es",
])
def test_wide_folder_matrix_six_cases(env, monkeypatch, case):
    fake_home = env.tmp / "fake_home"
    for name in ("Desktop", "Escritorio", "Documents", "Documentos", "Downloads", "Descargas"):
        (fake_home / name).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: fake_home))

    if case in ("drive_root", "unc_root"):
        target = "Z:\\" if case == "drive_root" else r"\\server\share"
        real_isdir = os.path.isdir
        real_path_is_dir = Path.is_dir
        real_path_exists = Path.exists
        real_lstat = os.lstat
        real_resolve = Path.resolve
        def _match(p) -> bool:
            s = str(p)
            return (s.rstrip("\\") if s.startswith("\\\\") else s) == target

        monkeypatch.setattr(os.path, "isdir", lambda p: _match(p) or real_isdir(p))
        monkeypatch.setattr(os, "lstat", lambda p, *a, **kw: (
            SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_reparse_tag=0) if _match(p) else real_lstat(p, *a, **kw)
        ))
        monkeypatch.setattr(Path, "resolve", lambda self, strict=False: self if _match(self) else real_resolve(self, strict=strict))
        monkeypatch.setattr(Path, "is_dir", lambda self: True if _match(self) else real_path_is_dir(self))
        monkeypatch.setattr(Path, "exists", lambda self: True if _match(self) else real_path_exists(self))
        if os.name != "nt":
            monkeypatch.setattr(Path, "is_absolute", lambda self: _match(self) or os.path.isabs(self))
    elif case == "home":
        target = str(fake_home)
    else:
        folder_map = {
            "desktop_en": "Desktop",
            "desktop_es": "Escritorio",
            "documents_en": "Documents",
            "documents_es": "Documentos",
            "downloads_en": "Downloads",
            "downloads_es": "Descargas",
        }
        target = str(fake_home / folder_map[case])

    env.picked["value"] = target
    resp = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert resp.status_code == 200, (case, resp.text)
    codes = {w["code"] for w in resp.json()["folder"]["warnings"]}
    assert "wide_folder" in codes, (case, codes)


@pytest.mark.parametrize("kind,value", [
    ("segment", "OneDrive"),
    ("segment", "OneDrive - ExampleOrg"),
    ("segment", "Dropbox"),
    ("segment", "Google Drive"),
    ("segment", "iCloudDrive"),
    ("segment", "Box"),
    ("segment", "Nextcloud"),
    ("env", "OneDrive"),
    ("env", "OneDriveConsumer"),
    ("env", "OneDriveCommercial"),
])
def test_cloud_synced_matrix_providers_and_env_vars(env, monkeypatch, kind, value):
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(var, raising=False)
    if kind == "segment":
        target = env.workspace / value / "client_proj"
        target.mkdir(parents=True)
    else:
        sync_root = env.tmp / f"sync_{value}"
        sync_root.mkdir(parents=True)
        monkeypatch.setenv(value, str(sync_root))
        target = sync_root / "client_proj"
        target.mkdir(parents=True)

    env.picked["value"] = str(target)
    resp = env.client.post("/gui/api/project-folders/pick", headers=env.auth, json={})
    assert resp.status_code == 200, (kind, value, resp.text)
    codes = {w["code"] for w in resp.json()["folder"]["warnings"]}
    assert "cloud_synced" in codes, (kind, value, codes)
