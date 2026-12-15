# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T70: authorizing a task group is the person's click in «Approvals», never an ``--actor``.

An agent or a script may ask for it (``POST`` or ``PATCH /api/v1/task-groups`` with ``authorized: true``, the CLI,
a snapshot import that marks a group authorized); only the click in the GUI, with its approval session cookie and
its one-time code, authorizes the group, once. Removing the authorization stays free. The framework's own creators
(the activities group, the single session the person launches, a plan a person approves) keep working as before.

Synthetic data in temporary folders, Mock mode: no executor, no model, no real GUI token.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import json
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from multiagent import cli
from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.executors.claude import ClaudeAdapter
from multiagent.executors.registry import ExecutorRegistry
from multiagent.gui import STATIC_DIR
from multiagent.gui.security import APPROVAL_COOKIE, APPROVAL_COOKIE_PATH
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices, ServiceError
from multiagent.services import user_approvals as approvals_module
from multiagent.services.assignment import AssignmentServices
from multiagent.tasks.envelopes import canonical_json
from launch_click_helpers import post_with_click
from test_executor_services import Fake
from test_gui_approvals_card import needs_node, run_node

AGENT = "agent:orchestrator"
WHERE = "Approve it in the GUI > Approvals"
PLAN = {
    "schema": "maf.project-template/1", "id": "synthetic-launch", "title": "Synthetic launch",
    "stages": [{"code": "RES", "title": "Research", "tasks": [{"id": "T01", "title": "Audience study"}]}],
}


@pytest.fixture
def env(tmp_path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        execution_backend="mock", gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings)
    token = ensure_token(settings.gui_token_file)
    app = create_app(services=services)
    app.state.approval_sessions.bootstrap_code = "synthetic-start-code"
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app, base_url="http://localhost") as client:
        opened = client.post("/gui/api/approvals/session", headers=headers, json={"code": "synthetic-start-code"})
        assert opened.status_code == 200, opened.text
        yield SimpleNamespace(services=services, client=client, headers=headers)
    services.runs.close()


def stage(services, group_id: str = "STAGE", *, tasks: int = 1, title: str = "Synthetic stage") -> None:
    """An unauthorized group with ``tasks`` open tasks, made in process as a project stage is."""
    services.tasks.create_group(group_id, title, actor="user:ana")
    for number in range(1, tasks + 1):
        services.tasks.create_task(group_id, f"{group_id}-T{number}", f"Synthetic task {number}", actor="user:ana")


def ask_by_patch(client, group_id: str = "STAGE", actor: str = AGENT) -> str:
    response = client.patch(f"/api/v1/task-groups/{group_id}", json={"actor": actor, "authorized": True})
    assert response.status_code == 409, response.text
    return response.json()["detail"]["details"]["approval_id"]


def click(env, approval_id: str, decision: str = "approve"):
    """The person's click in «Approvals»: a fresh one-time code for this approval, then the decision."""
    challenge = env.client.post(f"/gui/api/approvals/{quote(approval_id, safe='')}/challenge",
                                headers=env.headers, json={})
    assert challenge.status_code == 200, challenge.text
    return env.client.post(f"/gui/api/approvals/{quote(approval_id, safe='')}/decision", headers=env.headers,
                           json={"decision": decision, "code": challenge.json()["code"]})


def run_cli(monkeypatch, capsys, client, argv: list[str]) -> tuple[int, str, str]:
    monkeypatch.setattr(cli, "api_client", lambda: contextlib.nullcontext(client))
    code = 0
    try:
        cli.main(argv)
    except SystemExit as exc:
        code = exc.code
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def snapshot_body(key: str, group_id: str = "SNAP", *, actor: str = AGENT) -> dict:
    data = {"groups": [{"id": group_id, "title": "Imported stage", "authorized": True}],
            "tasks": [{"id": f"{group_id}-T1", "group_id": group_id, "title": "Imported task", "state": "open"}],
            "dependencies": []}
    return {"snapshot": data, "source_key": key, "source_ref": "doc://fixtures/orq-t70.json",
            "snapshot_sha256": hashlib.sha256(canonical_json(data)).hexdigest(), "actor": actor}


def authorizing_events(services, group_id: str) -> list[dict]:
    return [event for event in services.tasks.events(group_id=group_id)
            if event["type"] in ("group.created", "group.updated") and event["payload"].get("authorized") is True]


# --------------------------------------------------------------------------- asking, never granting

def test_patch_authorized_requests_approval_and_keeps_group(env):
    services, client = env.services, env.client
    stage(services, tasks=2)
    before = services.tasks.get_group("STAGE")
    response = client.patch("/api/v1/task-groups/STAGE",
                            json={"actor": AGENT, "authorized": True, "title": "Renamed by the agent"})
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_state" and detail["details"]["reason"] == "person_required"
    assert detail["details"]["group_id"] == "STAGE" and WHERE in detail["message"]
    approval_id = detail["details"]["approval_id"]
    assert services.tasks.get_group("STAGE") == before                  # the title did not change either
    item = services.user_approvals.status(approval_id)
    assert (item["kind"], item["state"], item["destination"]) == ("group_authorize", "pending", {"group_id": "STAGE"})
    assert item["location"]["title"] == "Synthetic stage"
    assert (item["location"]["tasks"], item["location"]["revision"]) == (2, before["revision"])
    assert item["location"]["requested_by"] == AGENT
    # asking again reuses the pending approval instead of piling up new ones
    assert ask_by_patch(client) == approval_id
    listed = client.get("/gui/api/approvals", headers=env.headers).json()["items"]
    assert [found["id"] for found in listed] == [approval_id]
    assert "group_authorize" in approvals_module.KINDS and "group_authorize" not in approvals_module.HIDDEN_KINDS


def test_create_authorized_creates_unauthorized_and_requests(env):
    services, client = env.services, env.client
    response = client.post("/api/v1/task-groups",
                           json={"id": "NEW", "title": "New stage", "actor": AGENT, "authorized": True})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["authorized"] is False and body["id"] == "NEW"
    approval_id = body["authorization_approval_id"]
    assert WHERE in body["authorization_message"]
    assert services.tasks.get_group("NEW")["authorized"] is False
    item = services.user_approvals.status(approval_id)
    assert (item["kind"], item["state"], item["destination"]) == ("group_authorize", "pending", {"group_id": "NEW"})
    assert (item["location"]["title"], item["location"]["tasks"], item["location"]["revision"]) == ("New stage", 0, 1)
    assert authorizing_events(services, "NEW") == []
    plain = client.post("/api/v1/task-groups", json={"id": "PLAIN", "title": "Plain stage", "actor": AGENT})
    assert plain.status_code == 201 and "authorization_approval_id" not in plain.json()
    assert [found["id"] for found in services.user_approvals.pending()] == [approval_id]


def test_unauthorize_is_free(env):
    services, client = env.services, env.client
    services.tasks.create_group("OPEN", "Open stage", actor="user:ana", authorized=True)
    # authorized: true on a group that is already authorized grants nothing and asks nothing; the rest applies
    kept = client.patch("/api/v1/task-groups/OPEN", json={"actor": AGENT, "authorized": True, "title": "Open stage 2"})
    assert kept.status_code == 200, kept.text
    assert (kept.json()["authorized"], kept.json()["title"]) == (True, "Open stage 2")
    off = client.patch("/api/v1/task-groups/OPEN", json={"actor": AGENT, "authorized": False})
    assert off.status_code == 200 and off.json()["authorized"] is False
    assert services.tasks.get_group("OPEN")["authorized"] is False
    assert services.user_approvals.pending() == []


def test_agent_actor_cannot_authorize(env, monkeypatch, capsys):
    services, client = env.services, env.client
    stage(services, "A")
    assert client.post("/api/v1/task-groups",
                       json={"id": "B", "title": "B", "actor": AGENT, "authorized": True}).status_code == 201
    assert client.patch("/api/v1/task-groups/A", json={"actor": AGENT, "authorized": True}).status_code == 409
    # a person's name typed as the actor is still only an actor: it asks too
    assert client.patch("/api/v1/task-groups/A", json={"actor": "user:operator", "authorized": True}).status_code == 409
    code, _, _ = run_cli(monkeypatch, capsys, client,
                         ["task-group", "create", "C", "--title", "C", "--authorized", "--actor", AGENT])
    assert code == 0
    code, _, _ = run_cli(monkeypatch, capsys, client, ["task-group", "update", "A", "--authorized", "--actor", AGENT])
    assert code == 2
    imported = client.post("/api/v1/task-snapshots/import", json=snapshot_body("orq-t70:agent", "D"))
    assert imported.status_code == 200, imported.text
    pending = services.user_approvals.pending()
    assert sorted(item["destination"]["group_id"] for item in pending) == ["A", "B", "C", "D"]

    # the GUI token alone decides nothing: without the approval session cookie, or without the one-time code
    cookie = client.cookies.get(APPROVAL_COOKIE)
    for item in pending:
        path = f"/gui/api/approvals/{quote(item['id'], safe='')}/decision"
        client.cookies.clear()
        without_cookie = client.post(path, headers=env.headers, json={"decision": "approve", "code": "guessed"})
        client.cookies.set(APPROVAL_COOKIE, cookie, path=APPROVAL_COOKIE_PATH)
        without_code = client.post(path, headers=env.headers, json={"decision": "approve"})
        for refused in (without_cookie, without_code):
            assert refused.status_code == 409, refused.text
            assert refused.json()["detail"]["details"]["reason"] == "user_click_required"
    # and the facade spends no approval that nobody approved, nor one decided by an agent
    of_a = next(item["id"] for item in pending if item["destination"]["group_id"] == "A")
    with pytest.raises(ServiceError) as unapproved:
        services.tasks.authorize_group_with_approval("A", of_a)
    assert unapproved.value.details["reason"] == "approval_not_approved"
    of_b = next(item["id"] for item in pending if item["destination"]["group_id"] == "B")
    services.user_approvals.decide(of_b, "approve", actor="agent:sneaky")
    with pytest.raises(ServiceError) as by_agent:
        services.tasks.authorize_group_with_approval("B", of_b)
    assert by_agent.value.details["reason"] == "approval_not_approved"

    assert [group["id"] for group in services.tasks.list_groups() if group["authorized"]] == []
    assert client.get("/api/v1/tasks/ready").json() == []
    for group_id in ("A", "B", "C", "D"):
        assert authorizing_events(services, group_id) == []
    claim = client.post("/api/v1/tasks/A-T1/transitions", json={"action": "claim", "actor": AGENT})
    assert claim.status_code == 409 and claim.json()["detail"]["details"]["reason"] == "group_not_authorized"


# --------------------------------------------------------------------------- the person's click

def test_person_click_authorizes_once(env):
    services, client = env.services, env.client
    stage(services, tasks=1)
    approval_id = ask_by_patch(client)
    response = click(env, approval_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "consumed"
    assert body["authorization"] == {"state": "authorized", "group_id": "STAGE", "revision": 2}
    group = services.tasks.get_group("STAGE")
    assert (group["authorized"], group["revision"]) == (True, 2)
    granted = authorizing_events(services, "STAGE")
    assert len(granted) == 1 and granted[0]["type"] == "group.updated"
    assert granted[0]["actor"] == "user:operator"
    assert granted[0]["payload"] == {"authorized": True, "approval_id": approval_id}
    deciders = [event["actor"] for event in services.tasks.store.events(limit=500)
                if event["ref"] == approval_id and event["type"] == "user_approval.decided"]
    assert deciders == ["user:gui"]
    assert services.tasks.transition("STAGE-T1", "claim", actor=AGENT)["status"] == "claimed"


def test_approval_used_twice_fails(env):
    services, client = env.services, env.client
    stage(services, tasks=1)
    approval_id = ask_by_patch(client)
    assert click(env, approval_id).status_code == 200
    again = client.post(f"/gui/api/approvals/{quote(approval_id, safe='')}/challenge", headers=env.headers, json={})
    assert again.status_code == 409
    with pytest.raises(ServiceError) as spent:
        services.tasks.authorize_group_with_approval("STAGE", approval_id)
    assert spent.value.status == 409 and spent.value.details["reason"] == "approval_not_approved"
    # once removed, the spent approval cannot give the authorization back
    assert client.patch("/api/v1/task-groups/STAGE", json={"actor": AGENT, "authorized": False}).status_code == 200
    with pytest.raises(ServiceError):
        services.tasks.authorize_group_with_approval("STAGE", approval_id)
    assert services.tasks.get_group("STAGE")["authorized"] is False
    assert ask_by_patch(client) != approval_id                         # a new request is a new approval
    assert len(authorizing_events(services, "STAGE")) == 1


def test_revision_changed_refuses(env):
    services, client = env.services, env.client
    stage(services, tasks=1)
    approval_id = ask_by_patch(client)
    renamed = client.patch("/api/v1/task-groups/STAGE", json={"actor": AGENT, "title": "Renamed after the request"})
    assert renamed.status_code == 200
    refused = click(env, approval_id)
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert detail["details"]["reason"] == "group_changed" and detail["details"]["group_id"] == "STAGE"
    assert "not authorized" in detail["message"]
    assert services.tasks.get_group("STAGE")["authorized"] is False
    assert services.user_approvals.status(approval_id)["state"] == "approved"     # decided, never spent
    # a task added after the request also changes what the person would authorize
    second = ask_by_patch(client)
    assert second != approval_id
    services.tasks.create_task("STAGE", "STAGE-T2", "Added later", actor=AGENT)
    late = click(env, second)
    assert late.status_code == 409 and late.json()["detail"]["details"]["reason"] == "group_changed"
    assert services.tasks.get_group("STAGE")["authorized"] is False
    assert authorizing_events(services, "STAGE") == []


def test_rejected_leaves_group_unauthorized(env):
    services, client = env.services, env.client
    created = client.post("/api/v1/task-groups", json={"id": "NO", "title": "Rejected", "actor": AGENT,
                                                       "authorized": True}).json()
    approval_id = created["authorization_approval_id"]
    response = click(env, approval_id, "reject")
    assert response.status_code == 200 and response.json()["state"] == "rejected"
    assert services.tasks.get_group("NO")["authorized"] is False
    with pytest.raises(ServiceError) as caught:
        services.tasks.authorize_group_with_approval("NO", approval_id)
    assert caught.value.details["reason"] == "approval_not_approved"
    assert authorizing_events(services, "NO") == []


# --------------------------------------------------------------------------- what stays as it was

def turn_on_claude(services, folder) -> None:
    """The person turned Claude on (a fake program, never run here): an app that is off is refused before the
    click and before any group (SEC-T09), so the run below is reached only with the app on."""
    config = copy.deepcopy(services.system.catalog.executor_routing)
    config["executors"]["claude_cli"]["enabled"] = True
    adapter = ClaudeAdapter(command=Fake(folder).command("claude"))
    services.system.catalog.executor_routing = config
    services.system.catalog.executor_routing_valid = True
    services.assignment = AssignmentServices(services, registry=ExecutorRegistry(config, [adapter]))


def test_internal_creators_unchanged(env, monkeypatch, tmp_path):
    services, client = env.services, env.client
    # 1. the activities group of a project is born authorized; its stages are born unauthorized
    planned = services.projects.plan(PLAN, key="syn")
    project = services.projects.create(PLAN, key="syn", plan_sha256=planned["plan_sha256"], actor="user:ana")
    activity = services.activities.start(project["id"], "Quick question", actor=AGENT)
    assert services.tasks.get_group(activity["group_id"])["authorized"] is True
    stages = [group for group in services.tasks.list_groups() if group.get("project_id") == project["id"]
              and group.get("kind") == "stage"]
    assert stages and all(group["authorized"] is False for group in stages)

    # 2. the single session the person launches in the GUI: its group is authorized when the run is asked for
    seen = {}

    def refuse(task_id, executor_id, *args, **kwargs):
        seen["group"] = services.tasks.get_group(services.tasks.get_task(task_id)["group_id"])
        raise ServiceError("invalid_state", "Synthetic refusal", status=409, details={"reason": "synthetic_refusal"})

    turn_on_claude(services, tmp_path / "fake-cli")
    monkeypatch.setattr(services.executors, "run_task", refuse)
    launched = post_with_click(client, services, "/gui/api/executors/launch", headers=env.headers,
                               json={"task": "Synthetic task", "executor_id": "claude_cli", "confirmed": True})
    assert launched.status_code == 409 and launched.json()["detail"]["details"]["reason"] == "synthetic_refusal"
    assert seen["group"]["authorized"] is True and seen["group"]["created_by"] == "user:operator"

    # 3. a plan a person approves creates its group authorized
    saved = services.plan_proposals.save(
        services.planning.propose("manual", {"group_id": "launch", "goal": "Launch product", "tasks": [
            {"id": "technical", "title": "Technical review", "workflow": "social_post", "depends_on": [],
             "inputs": {"topic": "Launch"}}]}),
        actor="agent:planner", channel="python")
    services.plan_proposals.approve(saved["id"], actor="user:ana", channel="python", expected_revision=1)
    assert services.tasks.get_group("launch")["authorized"] is True

    assert [item for item in services.user_approvals.pending() if item["kind"] == "group_authorize"] == []


def test_run_409_names_next_step(env):
    services, client = env.services, env.client
    stage(services, tasks=1)
    with pytest.raises(ServiceError) as caught:
        services.tasks.transition("STAGE-T1", "claim", actor=AGENT)
    error = caught.value
    assert error.status == 409 and error.code == "invalid_state"
    assert error.details["reason"] == "group_not_authorized" and error.details["group_id"] == "STAGE"
    assert "Approvals" in error.message and "--authorized" in error.message
    assert "Approvals" in error.details["next_step"]
    response = client.post("/api/v1/tasks/STAGE-T1/transitions", json={"action": "claim", "actor": AGENT})
    assert response.status_code == 409
    assert response.json()["detail"]["details"]["reason"] == "group_not_authorized"
    assert services.tasks.get_task("STAGE-T1")["status"] == "ready"


def test_cli_prints_approval_id(env, monkeypatch, capsys):
    services, client = env.services, env.client
    code, out, err = run_cli(monkeypatch, capsys, client, ["task-group", "create", "CLI-G", "--title", "From the CLI",
                                                           "--authorized", "--actor", AGENT])
    assert code == 0, err
    created = json.loads(out)                                   # stdout stays one JSON document for scripts
    approval_id = created["authorization_approval_id"]
    assert created["authorized"] is False
    assert approval_id in err and WHERE in err
    code, out, err = run_cli(monkeypatch, capsys, client, ["task-group", "update", "CLI-G", "--authorized",
                                                           "--actor", AGENT])
    assert code == 2, err
    asked = json.loads(out)
    assert asked["approval_id"] == approval_id and asked["authorized"] is False and asked["group_id"] == "CLI-G"
    assert approval_id in err and WHERE in err
    code, out, _ = run_cli(monkeypatch, capsys, client, ["task-group", "update", "CLI-G", "--not-authorized",
                                                         "--actor", AGENT])
    assert code == 0 and json.loads(out)["authorized"] is False
    assert services.tasks.get_group("CLI-G")["authorized"] is False


def test_pending_lists_group_authorize(env):
    services, client = env.services, env.client
    stage(services, tasks=3)
    approval_id = ask_by_patch(client)
    items = client.get("/gui/api/pending", headers=env.headers).json()["items"]
    item = next(found for found in items if found["id"] == f"approval:{approval_id}")
    assert item["type"] == "approval" and item["href"] == "#approvals/" + quote(approval_id, safe="")
    assert item["title"] == "Authorize the group: Synthetic stage"
    assert item["reason"].startswith("Its 3 tasks will be able to start") and "Approvals" in item["reason"]
    stage(services, "ONE", tasks=1, title="Single")
    one = ask_by_patch(client, "ONE")
    single = next(found for found in client.get("/gui/api/pending", headers=env.headers).json()["items"]
                  if found["id"] == f"approval:{one}")
    assert single["reason"].startswith("Its 1 task will be able to start")


# --------------------------------------------------------------------------- snapshot import (orchestrator's decision)

def test_snapshot_import_does_not_authorize(env, monkeypatch, capsys, tmp_path):
    services, client = env.services, env.client
    body = snapshot_body("orq-t70:snap")
    planned = client.post("/api/v1/task-snapshots/import", json={**body, "what_if": True})
    assert planned.status_code == 200 and services.user_approvals.pending() == []
    imported = client.post("/api/v1/task-snapshots/import", json=body)
    assert imported.status_code == 200, imported.text
    receipt = imported.json()
    asked = receipt["authorization_approvals"]
    assert [item["group_id"] for item in asked] == ["SNAP"] and WHERE in receipt["authorization_message"]
    assert services.user_approvals.status(asked[0]["approval_id"])["kind"] == "group_authorize"
    assert services.tasks.get_group("SNAP")["authorized"] is False
    assert client.get("/api/v1/tasks/ready").json() == []
    assert authorizing_events(services, "SNAP") == []
    # importing the same snapshot again gives the same receipt and the same pending approval
    again = client.post("/api/v1/task-snapshots/import", json=body)
    assert again.status_code == 200 and again.json()["authorization_approvals"] == asked
    # an import that was held can still be rolled back
    rolled = client.post("/api/v1/task-snapshots/orq-t70%3Asnap/rollback", json={"actor": AGENT})
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["state"] == "rolled_back"

    # the CLI import says where to approve, keeps stdout as JSON and authorizes nothing
    cli_body = snapshot_body("orq-t70:cli", "SNAPCLI")
    snapshot_file = tmp_path / "snapshot.json"
    snapshot_file.write_text(json.dumps({key: cli_body[key] for key in
                                         ("snapshot", "source_key", "source_ref", "snapshot_sha256")}),
                             encoding="utf-8")
    code, out, err = run_cli(monkeypatch, capsys, client, ["task", "snapshot", "import", str(snapshot_file),
                                                           "--actor", AGENT])
    assert code == 0, err
    approval_id = json.loads(out)["authorization_approvals"][0]["approval_id"]
    assert approval_id in err and WHERE in err
    assert services.tasks.get_group("SNAPCLI")["authorized"] is False
    # only the person's click authorizes the imported group
    assert click(env, approval_id).status_code == 200
    assert services.tasks.get_group("SNAPCLI")["authorized"] is True
    assert [task["id"] for task in client.get("/api/v1/tasks/ready").json()] == ["SNAPCLI-T1"]


def test_snapshot_import_with_several_groups_asks_once_per_group(env):
    services, client = env.services, env.client
    groups = [{"id": gid, "title": f"Imported {gid}", "authorized": True} for gid in ("MA", "MB", "MC")]
    tasks = [{"id": f"{gid}-T1", "group_id": gid, "title": "Imported task", "state": "open"}
             for gid in ("MA", "MB", "MC")]
    data = {"groups": groups, "tasks": tasks, "dependencies": []}
    body = {"snapshot": data, "source_key": "orq-t70:multi", "source_ref": "doc://fixtures/orq-t70.json",
            "snapshot_sha256": hashlib.sha256(canonical_json(data)).hexdigest(), "actor": AGENT}
    imported = client.post("/api/v1/task-snapshots/import", json=body)
    assert imported.status_code == 200, imported.text
    asked = imported.json()["authorization_approvals"]
    assert sorted(item["group_id"] for item in asked) == ["MA", "MB", "MC"]
    assert len({item["approval_id"] for item in asked}) == 3
    assert len(services.user_approvals.pending()) == 3
    for gid in ("MA", "MB", "MC"):
        assert services.tasks.get_group(gid)["authorized"] is False
        assert authorizing_events(services, gid) == []


# --------------------------------------------------------------------------- the card in «Approvals»

@needs_node
def test_group_authorize_card_texts():
    out = run_node("""
      const item = {
        id: "grp-1", kind: "group_authorize", destination: { group_id: "STAGE" },
        location: { title: "Etapa sintética", tasks: 3, revision: 2, requested_by: "agent:orchestrator" },
        secret_types: [], masked_sample: "", created_at: "2026-12-09T20:00:00Z", sha256: "d".repeat(64),
      };
      const one = { ...item, id: "grp-2", location: { ...item.location, tasks: 1 } };
      const view = approvals.describeApproval(item);
      const changed = approvals.approvalErrorInfo({
        status: 409, code: "invalid_state", message: "server text", details: { reason: "group_changed" },
      });
      const i18n = await import(new URL("./i18n.js", %s).href);
      const en = i18n.default.en;
      const es = i18n.default.es;
      const keys = Object.keys(en).filter((key) => key.includes("group_authorize") || key.includes(".group."));
      console.log(JSON.stringify({
        view, one: approvals.describeApproval(one), changed,
        keys, missingEs: keys.filter((key) => !(key in es)),
      }));
    """ % json.dumps((STATIC_DIR / "extensions" / "approvals" / "model.js").as_uri()))
    view = out["view"]
    assert view["title"] == "Autorizar el grupo «Etapa sintética»"
    assert view["reason"].startswith("Sus 3 tareas podrán empezar")
    assert view["destination"] == "Grupo STAGE"
    assert "3 tareas" in view["location"] and "revisión 2" in view["location"] and "agent:orchestrator" in view["location"]
    assert view["showSample"] is False and view["approveLabel"] == "Aprobar"
    assert out["one"]["reason"].startswith("Su 1 tarea podrá empezar")
    assert out["changed"]["stale"] is True and "cambió" in out["changed"]["message"]
    assert out["keys"] and out["missingEs"] == []
