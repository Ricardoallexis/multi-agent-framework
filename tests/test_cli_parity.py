# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Parity checks between CLI commands and the HTTP API (G4a-T10)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from multiagent import cli
from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.services import ApplicationServices

BUNDLE = Path(__file__).parent / "fixtures" / "bundles" / "spec_review"
GENERIC_RUN = [
    "run",
    "--project",
    "CLI parity",
    "--workflow",
    "spec_review",
    "--bundle",
    "team",
    "--input",
    "spec_text=Users can reset a password by email.",
]


class _ClientContext:
    """Keep the shared TestClient open across the CLI's per-request context."""

    def __init__(self, client: TestClient):
        self.client = client

    def __enter__(self) -> TestClient:
        return self.client

    def __exit__(self, exc_type, exc, traceback) -> bool:
        return False


def make_services(root: Path) -> ApplicationServices:
    settings = Settings(
        _env_file=None,
        local_dir=root,
        worker_enabled=False,
        mock_mode=True,
        gemini_api_key="",
        openai_api_key="",
        openai_enabled=False,
    )
    return ApplicationServices.create(settings, bundles={"team": BUNDLE})


def invoke_cli(monkeypatch, capsys, client: TestClient, args: list[str]) -> str:
    monkeypatch.setattr(cli, "api_client", lambda: _ClientContext(client))
    try:
        cli.main(args)
    except SystemExit as exc:
        assert exc.code == 1
    captured = capsys.readouterr()
    return captured.out if captured.out else captured.err


def process_bundle_run(services: ApplicationServices) -> None:
    runtime = services.runs._bundle_runtime("team")
    assert runtime is not None and runtime.worker.process_once()


def test_run_report_cli_matches_http(monkeypatch, capsys, tmp_path):
    services = make_services(tmp_path / "local")
    with TestClient(create_app(services=services, gui=False), base_url="http://localhost") as client:
        run = client.post("/api/v1/runs", params={"bundle": "team"}, json={
            "project_name": "Report", "workflow_id": "spec_review",
            "inputs": {"spec_text": "Synthetic private fixture"},
        })
        assert run.status_code == 202
        run_id = run.json()["id"]
        expected = client.get(f"/api/v1/runs/{run_id}/report")
        assert expected.status_code == 200
        actual = invoke_cli(monkeypatch, capsys, client, ["run-report", run_id])
        assert json.loads(actual) == expected.json()
        markdown = invoke_cli(monkeypatch, capsys, client, ["run-report", run_id, "--format", "markdown"])
        assert markdown.strip() == client.get(f"/api/v1/runs/{run_id}/report",
                                              params={"format": "markdown"}).text.strip()
    services.runs.close()


def test_run_document_cli_matches_http(monkeypatch, capsys, tmp_path):
    services = make_services(tmp_path / "local")
    with TestClient(create_app(services=services, gui=False), base_url="http://localhost") as client:
        run = client.post("/api/v1/runs", params={"bundle": "team"}, json={
            "project_name": "Document", "workflow_id": "spec_review",
            "inputs": {"spec_text": "Synthetic private fixture"},
        })
        assert run.status_code == 202
        run_id = run.json()["id"]
        process_bundle_run(services)
        assert client.get(f"/api/v1/runs/{run_id}/document.md").status_code == 409  # waiting for a review
        for _ in range(6):  # approve each review checkpoint as the service does, until the run completes
            if services.runs.get(run_id)["status"] == "completed":
                break
            services.runs.approve(run_id, recorded_only=True, channel="api")
            if services.runs.get(run_id)["status"] == "queued":
                process_bundle_run(services)
        expected = client.get(f"/api/v1/runs/{run_id}/document.md")
        assert expected.status_code == 200, expected.text
        assert invoke_cli(monkeypatch, capsys, client, ["run-document", run_id]) == expected.text
    services.runs.close()


def test_cli_workflow_listing_matches_http(monkeypatch, capsys, tmp_path):
    services = make_services(tmp_path / "local")
    with TestClient(create_app(services=services, gui=False), base_url="http://localhost") as client:
        expected = client.get("/api/v1/workflows", params={"bundle": "team"})
        assert expected.status_code == 200

        actual = invoke_cli(
            monkeypatch,
            capsys,
            client,
            ["workflows", "--bundle", "team"],
        )

    assert json.loads(actual) == expected.json()
    services.runs.close()


def test_cli_mock_run_matches_http(monkeypatch, capsys, tmp_path):
    services = make_services(tmp_path / "local")
    with TestClient(create_app(services=services, gui=False), base_url="http://localhost") as client:
        assert client.get("/api/v1/health").json()["dry_run"] is True

        cli_run = json.loads(invoke_cli(monkeypatch, capsys, client, GENERIC_RUN))
        http_response = client.post(
            "/api/v1/runs",
            params={"bundle": "team"},
            json={
                "project_name": "CLI parity",
                "workflow_id": "spec_review",
                "inputs": {"spec_text": "Users can reset a password by email."},
            },
        )
        assert http_response.status_code == 202
        http_run = http_response.json()

        assert (cli_run["status"], cli_run["workflow_id"], cli_run["bundle"]) == (
            http_run["status"],
            http_run["workflow_id"],
            http_run["bundle"],
        ) == ("queued", "spec_review", "team")

        process_bundle_run(services)
        process_bundle_run(services)
        cli_state = services.runs.get(cli_run["id"])
        http_state = client.get(f"/api/v1/runs/{http_run['id']}").json()
        assert (cli_state["status"], cli_state["waiting_step"]) == (
            http_state["status"],
            http_state["waiting_step"],
        ) == ("waiting_human", "assess_risks")

    services.runs.close()


def test_cli_validation_error_matches_http(monkeypatch, capsys, tmp_path):
    services = make_services(tmp_path / "local")
    with TestClient(create_app(services=services, gui=False), base_url="http://localhost") as client:
        response = client.get("/api/v1/workflows/bad.id")
        assert response.status_code == 422
        detail = response.json()["detail"]

        cli_error = invoke_cli(monkeypatch, capsys, client, ["workflows", "bad.id"])

    assert f"HTTP {response.status_code}" in cli_error
    assert detail["code"] in cli_error
    assert detail["message"] in cli_error
    assert detail["details"]["issues"][0]["code"] in cli_error
    services.runs.close()


def test_cli_assignment_uses_http_and_anonymous_accept_stays_manual(monkeypatch, capsys, tmp_path):
    services = make_services(tmp_path / "assignment")
    services.tasks.create_group("ORQ", "Authorized", actor="test", authorized=True)
    task = services.tasks.create_task("ORQ", "ORQ-CLI", "CLI assignment", actor="test")
    with TestClient(create_app(services=services, gui=False), base_url="http://localhost") as client:
        preview = json.loads(invoke_cli(
            monkeypatch, capsys, client,
            ["task", "assignment", "preview", task["id"], "--profile-id", "unknown-profile"],
        ))
        direct = client.post(f"/api/v1/tasks/{task['id']}/assignment/preview",
                             json={"profile_id": "unknown-profile"})
        assert direct.status_code == 200
        assert preview == direct.json()

        accepted = json.loads(invoke_cli(
            monkeypatch, capsys, client,
            ["task", "assignment", "accept", task["id"], preview["preview_token"], "--acknowledge"],
        ))
        assert accepted["decision"]["status"] == "manual"
        assert "operator_context_unverified" in accepted["decision"]["reason_codes"]
        assert services.tasks.get_task(task["id"])["state"] == "open"
    services.runs.close()


def test_every_cli_help_text_renders():
    """Python 3.14 refuses a help text with a bare % when the parser is built; render every help everywhere."""
    import argparse

    def walk(parser):
        assert parser.format_help()
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for sub in action.choices.values():
                    walk(sub)

    walk(cli.build_parser())


def test_bundle_group_has_its_four_commands():
    parser = cli.build_parser()
    for argv, command in ((["bundle", "install", "demo", "folder"], "install"), (["bundle", "list"], "list"),
                          (["bundle", "remove", "demo"], "remove"),
                          (["bundle", "reinstall", "demo", "folder"], "reinstall")):
        args = parser.parse_args(argv)
        assert args.func is cli.cmd_bundle and args.bundle_command == command
        if command != "list":
            assert args.actor == "user:local"
    assert parser.parse_args(["bundle-scan", "demo"]).func is cli.cmd_bundle_scan
    assert parser.parse_args(["bundle-validate", "demo"]).func is cli.cmd_bundle_validate


def test_office_group_has_its_six_commands():
    parser = cli.build_parser()
    for argv, command in ((["office", "import", "folder"], "import"), (["office", "list"], "list"),
                          (["office", "show", "demo"], "show"), (["office", "remove", "demo"], "remove"),
                          (["office", "reimport", "demo", "folder"], "reimport"),
                          (["office", "export", "demo"], "export")):
        args = parser.parse_args(argv)
        assert args.func is cli.cmd_office and args.office_command == command
        if command in ("import", "remove", "reimport"):
            assert args.actor == "user:local"
    assert parser.parse_args(["office", "import", "folder", "--into", "demo"]).into == "demo"
    assert parser.parse_args(["office", "remove", "demo", "--area", "notices"]).area == "notices"
    assert parser.parse_args(["office", "remove", "demo"]).area is None
    export = parser.parse_args(["office", "export", "demo", "--area", "notices", "--include-code", "--output", "out.zip"])
    assert (export.area, export.include_code, export.output) == ("notices", True, "out.zip")


def test_office_group_has_privacy():
    """SEN-T01: ``office privacy ID`` shows the levels; ``--area``, ``--sensitive`` and ``--local-only`` raise one."""
    parser = cli.build_parser()
    args = parser.parse_args(["office", "privacy", "demo"])
    assert args.func is cli.cmd_office and args.office_command == "privacy"
    assert (args.office_id, args.area, args.sensitive, args.local_only, args.actor) == ("demo", None, False, False, "user:local")
    args = parser.parse_args(["office", "privacy", "demo", "--area", "reception", "--sensitive", "--local-only", "--actor", "user:ana"])
    assert (args.area, args.sensitive, args.local_only, args.actor) == ("reception", True, True, "user:ana")


def test_office_plan_draft_cli_requests_api(monkeypatch, capsys):
    requests = []

    def fake_api_json(method, path, *, json_body=None, **_kwargs):
        requests.append((method, path, json_body))
        return {"schema": "maf.new-session-plan/1"}

    monkeypatch.setattr(cli, "_api_json", fake_api_json)
    cli.main(["office", "plan-draft", "demo", "Test plan", "--confirm-cloud", "--json"])
    assert requests == [("POST", "/api/v1/offices/demo/plan-draft",
                         {"text": "Test plan", "confirm_cloud": True})]
    assert json.loads(capsys.readouterr().out) == {"schema": "maf.new-session-plan/1"}


def test_office_scene_cli_requests_api_and_renders_members(monkeypatch, capsys):
    parser = cli.build_parser()
    args = parser.parse_args(["office", "scene", "demo"])
    assert args.func is cli.cmd_office and args.office_command == "scene" and args.json is False
    requests = []

    def fake_api_json(method, path, *, json_body=None, **_kwargs):
        requests.append((method, path, json_body))
        return {"areas": [{"name": "Reception", "label": "En curso",
                           "members": [{"name": "Writer", "label": "Espera tu revisión",
                                        "worker": "local_default"}]}]}

    monkeypatch.setattr(cli, "_api_json", fake_api_json)
    cli.main(["office", "scene", "demo"])
    assert requests == [("GET", "/api/v1/offices/demo/scene", None)]
    assert capsys.readouterr().out.splitlines() == [
        "Reception: En curso",
        "  Writer: Espera tu revisión (local_default)",
    ]


def test_task_result_recover_asks_and_recover_finish_records_and_neither_takes_an_actor(monkeypatch, capsys, tmp_path):
    """ORQ-T69: the CLI asks for a recovered result and records it after the person's click; it never approves."""
    calls = []

    class Envelopes:
        def request_recovered_result(self, task_id, result=None, *, source):
            calls.append(("recover", task_id, result, source))
            return {"approval_id": "ap-1", "task_id": task_id, "attempt": 1, "notes": [],
                    "message": 'Complete this request in "Approvals"'}

        def submit_recovered_result(self, task_id, *, approval_id):
            calls.append(("recover-finish", task_id, approval_id))
            return {"task": {"id": task_id, "state": "submitted"}, "recovered_by": "user:gui"}

    monkeypatch.setattr(cli, "_envelope_services", lambda: Envelopes())
    result = tmp_path / "result.json"
    result.write_text(json.dumps({"summary": "Recovered."}), encoding="utf-8")
    parser = cli.build_parser()
    args = parser.parse_args(["task", "result", "recover", "T1", "--file", str(result), "--source", "the app session"])
    assert args.func is cli.cmd_task_result
    assert (args.operation, args.target, args.file, args.source) == ("recover", "T1", str(result), "the app session")
    args = parser.parse_args(["task", "result", "recover-finish", "T1", "--approval", "ap-1"])
    assert (args.func, args.operation, args.target, args.approval) == (cli.cmd_task_result, "recover-finish", "T1", "ap-1")

    cli.main(["task", "result", "recover", "T1", "--file", str(result), "--source", "the app session"])
    asked = capsys.readouterr().out
    cli.main(["task", "result", "recover", "T1", "--source", "rejected:1"])
    capsys.readouterr()
    cli.main(["task", "result", "recover-finish", "T1", "--approval", "ap-1"])
    finished = capsys.readouterr().out
    assert calls == [("recover", "T1", {"summary": "Recovered."}, "the app session"),
                     ("recover", "T1", None, "rejected:1"), ("recover-finish", "T1", "ap-1")]
    assert "ap-1" in asked and "GUI > Approvals" in asked and '"submitted"' in finished

    for argv in (["task", "result", "recover", "T1", "--source", "rejected:1", "--actor", "user:me"],
                 ["task", "result", "recover-finish", "T1", "--approval", "ap-1", "--actor", "executor:claude_cli"],
                 ["task", "result", "recover", "T1"],                              # --source is required
                 ["task", "result", "recover-finish", "T1"]):                      # --approval is required
        with pytest.raises(SystemExit) as exited:
            cli.main(argv)
        assert exited.value.code == 1, argv
        assert "ERROR" in capsys.readouterr().err
    with pytest.raises(SystemExit) as exited:                                      # there is no --yes
        parser.parse_args(["task", "result", "recover-finish", "T1", "--approval", "ap-1", "--yes"])
    assert exited.value.code == 2
    assert len(calls) == 3
