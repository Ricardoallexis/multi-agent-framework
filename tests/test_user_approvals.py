# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""One-use GUI approval protocol with a synthetic secret and controlled clock."""
from __future__ import annotations

import hashlib
import contextlib
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent import cli
from multiagent.config import Settings
from multiagent.contracts import SocialPostRequest
from multiagent.gui.security import APPROVAL_COOKIE, APPROVAL_COOKIE_PATH
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices, ServiceError

SECRET = "synthetic-private-key-DO-NOT-SEND-927361"
DIGEST = hashlib.sha256(SECRET.encode()).hexdigest()
DESTINATION = {"provider": "synthetic", "model": "fake"}


@pytest.fixture
def env(tmp_path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False,
                        mock_mode=True, gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    app = create_app(services=services)
    app.state.approval_sessions.bootstrap_code = "synthetic-start-code"
    clock = [1000.0]
    app.state.approval_sessions.clock = lambda: clock[0]
    with TestClient(app, base_url="http://localhost") as client:
        yield services, client, {"Authorization": f"Bearer {token}"}, clock
    services.runs.close()


def request(services):
    return services.user_approvals.request(kind="secret_send", destination=DESTINATION,
                                          location={"run": "synthetic-run", "step": "create"},
                                          secret_types=["private_key"], masked_sample="synthetic…927361",
                                          sha256=DIGEST)


def post(client, headers, path, body):
    return client.post("/gui/api/approvals" + path, headers=headers, json=body)


def session(client, headers):
    result = post(client, headers, "/session", {"code": "synthetic-start-code"})
    assert result.status_code == 200, result.text
    return result


def test_session_cookie_single_exchange_and_restart(env):
    services, client, headers, _ = env
    first = session(client, headers)
    cookie = first.headers["set-cookie"]
    assert "httponly" in cookie.lower() and "samesite=strict" in cookie.lower()
    assert "path=" + APPROVAL_COOKIE_PATH in cookie.lower()
    again = post(client, headers, "/session", {"code": "synthetic-start-code"})
    assert again.status_code == 409 and "restart the GUI" in again.text
    approval = request(services)
    replacement = create_app(services=services)
    replacement.state.approval_sessions.bootstrap_code = "another-start-code"
    with TestClient(replacement, base_url="http://localhost") as restarted:
        restarted.cookies.set(APPROVAL_COOKIE, client.cookies.get(APPROVAL_COOKIE), path=APPROVAL_COOKIE_PATH)
        result = post(restarted, headers, f"/{approval['id']}/challenge", {})
        assert result.status_code == 409
        assert result.json()["detail"]["details"]["reason"] == "user_click_required"


def test_decision_needs_token_cookie_and_fresh_matching_code(env):
    services, client, headers, clock = env
    a = request(services)
    b = request(services)
    assert client.get("/gui/api/approvals", headers=headers).json()["items"][0]["id"] == a["id"]
    session(client, headers)
    path = f"/{a['id']}/decision"
    missing_code = post(client, headers, path, {"decision": "approve"})
    assert missing_code.status_code == 409
    assert missing_code.json()["detail"]["details"]["reason"] == "user_click_required"
    without_token = post(client, {}, path, {"decision": "approve", "code": "x"})
    assert without_token.status_code == 401
    code = post(client, headers, f"/{a['id']}/challenge", {}).json()["code"]
    client.cookies.clear()
    without_cookie = post(client, headers, path, {"decision": "approve", "code": code})
    assert without_cookie.status_code == 409
    assert without_cookie.json()["detail"]["details"]["reason"] == "user_click_required"
    session_cookie = env[1].app.state.approval_sessions._session
    client.cookies.set(APPROVAL_COOKIE, session_cookie, path=APPROVAL_COOKIE_PATH)
    with pytest.raises(HTTPException) as other_digest:
        client.app.state.approval_sessions.verify(a["id"], "0" * 64, session_cookie, code)
    assert other_digest.value.detail["details"]["reason"] == "user_click_required"
    wrong_id = post(client, headers, f"/{b['id']}/decision", {"decision": "approve", "code": code})
    assert wrong_id.status_code == 409
    clock[0] += 120
    expired = post(client, headers, path, {"decision": "approve", "code": code})
    assert expired.status_code == 409
    assert services.user_approvals.status(a["id"])["state"] == "pending"
    fresh = post(client, headers, f"/{a['id']}/challenge", {}).json()["code"]
    decided = post(client, headers, path, {"decision": "approve", "code": fresh})
    assert decided.status_code == 200 and decided.json()["state"] == "approved"
    assert post(client, headers, path, {"decision": "approve", "code": fresh}).status_code == 409
    assert not services.user_approvals.consume(a["id"], sha256="0" * 64, destination=DESTINATION)
    assert not services.user_approvals.consume(a["id"], sha256=DIGEST, destination="other")
    assert services.user_approvals.consume(a["id"], sha256=DIGEST, destination=DESTINATION)
    assert not services.user_approvals.consume(a["id"], sha256=DIGEST, destination=DESTINATION)
    assert services.user_approvals.status(a["id"])["state"] == "consumed"


def test_rejection_and_events_never_store_secret(env):
    services, client, headers, _ = env
    approval = request(services)
    session(client, headers)
    code = post(client, headers, f"/{approval['id']}/challenge", {}).json()["code"]
    result = post(client, headers, f"/{approval['id']}/decision", {"decision": "reject", "code": code})
    assert result.status_code == 200 and result.json()["state"] == "rejected"
    assert not services.user_approvals.consume(approval["id"], sha256=DIGEST, destination=DESTINATION)
    events = services.tasks.store.events(limit=500)
    assert SECRET not in str(events)
    assert {e["type"] for e in events if e["ref"] == approval["id"]} == {
        "user_approval.requested", "user_approval.decided"}


def test_bundle_load_service_requires_ack_without_writing_event(env):
    services, _, _, _ = env
    approval = services.user_approvals.request(
        kind="bundle_load", destination={"bundle": "synthetic", "kind": "bundle_load"},
        location={"bundle": "synthetic"}, sha256=DIGEST)
    with pytest.raises(ServiceError) as error:
        services.user_approvals.decide(approval["id"], "approve")
    assert (error.value.status, error.value.code) == (422, "risk_ack_required")
    assert services.user_approvals.status(approval["id"])["state"] == "pending"
    assert [e["type"] for e in services.tasks.store.events(limit=500) if e["ref"] == approval["id"]] == [
        "user_approval.requested"]
    decided = services.user_approvals.decide(approval["id"], "approve", risk_ack=True)
    assert decided["risk_ack"] is True
    assert services.user_approvals.status(approval["id"])["risk_ack"] is True


def test_osv_query_does_not_need_ack(env):
    services, _, _, _ = env
    approval = services.user_approvals.request(
        kind="osv_query", destination={"bundle": "synthetic", "kind": "osv_query"},
        location="synthetic manifests", sha256=DIGEST)
    assert services.user_approvals.decide(approval["id"], "approve")["state"] == "approved"


def test_run_approval_channels_require_click_but_rejection_works(env, monkeypatch):
    services, client, headers, _ = env
    created = services.system.run_service.create_run(SocialPostRequest(
        project_name="Synthetic", objective="Synthetic approval", topic="Synthetic topic",
        use_brand_context=False, pipeline_mode="full"))
    run_id = created["id"]
    services.system.store.update_run(run_id, status="waiting_human", waiting_reason="secret_review",
                                     waiting_step="create", waiting_attempt=1)
    api = client.post(f"/api/v1/runs/{run_id}/approve")
    gui = client.post(f"/gui/api/runs/{run_id}/approve", headers=headers, json={})
    for result in (api, gui):
        assert result.status_code == 409, result.text
        assert result.json()["detail"]["details"]["reason"] == "user_click_required"
        assert "Aprobaciones" in result.json()["detail"]["details"]["where"]
    monkeypatch.setattr(cli, "api_client", lambda: contextlib.nullcontext(client))
    monkeypatch.setattr(cli, "get_settings", lambda: services.settings)
    with pytest.raises(RuntimeError, match="user_click_required"):
        cli.cmd_approve(SimpleNamespace(run_id=run_id))
    with pytest.raises(RuntimeError, match="user_click_required"):
        cli._approve_with_token(run_id)
    assert services.system.store.get_run(run_id)["status"] == "waiting_human"
    rejected = client.post(f"/api/v1/runs/{run_id}/reject", json={"feedback": "No permitir"})
    assert rejected.status_code == 200, rejected.text
    assert services.system.store.get_run(run_id)["status"] == "rejected"


def test_executor_activate_is_a_kind_but_never_listed(env):
    """EJE-T01: the fixed note of «Activar» decides it; «Aprobaciones» and «Pendientes» never show it."""
    from multiagent.services import user_approvals as module

    services, client, headers, _ = env
    assert "executor_activate" in module.KINDS and "executor_activate" in module.HIDDEN_KINDS
    hidden = services.user_approvals.request(kind="executor_activate", destination={"executor": "claude_cli"},
                                             location={"source": "executor_activation"}, sha256="c" * 64)
    shown = request(services)
    assert [item["id"] for item in services.user_approvals.pending()] == [shown["id"]]
    assert [item["id"] for item in client.get("/gui/api/approvals", headers=headers).json()["items"]] == [shown["id"]]
    assert services.user_approvals.status(hidden["id"])["state"] == "pending"       # still decidable by id
    assert services.user_approvals.pending_like("executor_activate", sha256="c" * 64,
                                                destination={"executor": "claude_cli"})["id"] == hidden["id"]


def test_office_privacy_change_is_a_kind_but_never_listed(env):
    """SEN-T01: lowering the level of an area is decided only in «Privacidad»; «Aprobaciones» and «Pendientes» never show it."""
    from multiagent.services import user_approvals as module

    services, client, headers, _ = env
    assert "office_privacy_change" in module.KINDS and "office_privacy_change" in module.HIDDEN_KINDS
    assert module.HIDDEN_KINDS == frozenset({"executor_activate", "office_privacy_change", "office_install",
                                             "folder_write", "run_person_approve", "effort_check", "executor_launch_click"})
    hidden = services.user_approvals.request(kind="office_privacy_change", destination={"office": "demo", "area": "reception"},
                                             location={"source": "office_privacy"}, sha256="d" * 64)
    shown = request(services)
    assert [item["id"] for item in services.user_approvals.pending()] == [shown["id"]]
    assert [item["id"] for item in client.get("/gui/api/approvals", headers=headers).json()["items"]] == [shown["id"]]
    assert services.user_approvals.status(hidden["id"])["state"] == "pending"


def test_office_install_requires_ack_when_the_card_asks(env):
    services, client, headers, _ = env
    required = services.user_approvals.request(
        kind="office_install", destination={"office": "demo", "kind": "office_install"},
        location={"stage_id": "a" * 32, "level": "code", "risk_ack_required": True}, sha256=DIGEST)
    with pytest.raises(ServiceError) as service_error:
        services.user_approvals.decide(required["id"], "approve")
    assert (service_error.value.status, service_error.value.code) == (422, "risk_ack_required")
    assert services.user_approvals.status(required["id"])["state"] == "pending"

    session(client, headers)
    challenge = post(client, headers, f"/{required['id']}/challenge", {}).json()["code"]
    rejected_attempt = post(client, headers, f"/{required['id']}/decision",
                            {"decision": "approve", "code": challenge, "risk_ack": False})
    assert rejected_attempt.status_code == 422
    assert rejected_attempt.json()["detail"]["code"] == "risk_ack_required"
    approved = post(client, headers, f"/{required['id']}/decision",
                    {"decision": "approve", "code": challenge, "risk_ack": True})
    assert approved.status_code == 200 and approved.json()["risk_ack"] is True

    optional = services.user_approvals.request(
        kind="office_install", destination={"office": "data", "kind": "office_install"},
        location={"stage_id": "b" * 32, "level": "data", "risk_ack_required": False}, sha256="e" * 64)
    challenge = post(client, headers, f"/{optional['id']}/challenge", {}).json()["code"]
    approved_without_ack = post(client, headers, f"/{optional['id']}/decision",
                                {"decision": "approve", "code": challenge})
    assert approved_without_ack.status_code == 200
    assert approved_without_ack.json()["state"] == "approved"


def test_result_recover_is_listed_and_spent_once_for_the_same_digest_and_task(env):
    """ORQ-T69: a person approves a recovered task result in «Aprobaciones»; it shows there and in «Pendientes»."""
    from multiagent.services import user_approvals as module

    services, client, headers, _ = env
    assert "result_recover" in module.KINDS and "result_recover" not in module.HIDDEN_KINDS
    destination = {"task_id": "T1", "attempt": 1}
    item = services.user_approvals.request(
        kind="result_recover", destination=destination, sha256="f" * 64,
        location={"source": "rejected:1", "executor": "executor:claude_cli", "summary": "Reviewed the module."})
    assert [found["id"] for found in services.user_approvals.pending()] == [item["id"]]
    assert [found["id"] for found in client.get("/gui/api/approvals", headers=headers).json()["items"]] == [item["id"]]
    assert not services.user_approvals.consume(item["id"], sha256="f" * 64, destination=destination)    # pending

    session(client, headers)
    code = post(client, headers, f"/{item['id']}/challenge", {}).json()["code"]
    decided = post(client, headers, f"/{item['id']}/decision", {"decision": "approve", "code": code})
    assert decided.status_code == 200 and decided.json()["state"] == "approved"

    assert not services.user_approvals.consume(item["id"], sha256="0" * 64, destination=destination)
    assert not services.user_approvals.consume(item["id"], sha256="f" * 64, destination={"task_id": "T2", "attempt": 1})
    assert not services.user_approvals.consume(item["id"], sha256="f" * 64, destination={"task_id": "T1", "attempt": 2})
    assert services.user_approvals.consume(item["id"], sha256="f" * 64, destination=destination)
    assert not services.user_approvals.consume(item["id"], sha256="f" * 64, destination=destination)
    assert [event["actor"] for event in services.tasks.store.events(limit=500)
            if event["ref"] == item["id"] and event["type"] == "user_approval.decided"] == ["user:gui"]
