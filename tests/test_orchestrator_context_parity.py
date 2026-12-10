"""The orchestrator context report has the same public contract in Python, HTTP and CLI."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from multiagent import cli
from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.services import ApplicationServices


class _ClientContext:
    def __init__(self, client):
        self.client = client

    def __enter__(self):
        return self.client

    def __exit__(self, *_args):
        return False


@pytest.fixture
def env(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False,
                        execution_backend="mock", mock_mode=True, gemini_api_key="",
                        openai_api_key="", openai_enabled=False,
                        availability_orchestrator_threshold=0.55)
    services = ApplicationServices.create(settings)
    document = services.planning.propose("manual", {"group_id": "launch", "goal": "Launch product",
        "tasks": [{"id": "technical", "title": "Technical review", "workflow": "social_post",
                   "depends_on": [], "inputs": {"topic": "Launch"}}]})
    proposal_id = services.plan_proposals.save(document, actor="user:operator")["id"]
    calls = []
    monkeypatch.setattr(services.executors, "run_task", lambda *args, **kwargs: calls.append((args, kwargs)))
    with TestClient(create_app(services=services, gui=False), base_url="http://localhost") as client:
        monkeypatch.setattr(cli, "api_client", lambda: _ClientContext(client))
        yield services, client, proposal_id, calls
    services.runs.close()


def _body(used, measured_at, **changes):
    return {"scope": "orchestrator", "used_tokens": used, "window_tokens": 550_000,
            "source": "manual", "orchestrator_session": "parent-session",
            "measured_at": measured_at, "model": "test-model", **changes}


def _cli(capsys, proposal_id, body):
    cli.main(["plan", "context-report", proposal_id, "--used-tokens", str(body["used_tokens"]),
              "--window-tokens", str(body["window_tokens"]), "--source", body["source"],
              "--session", body["orchestrator_session"], "--measured-at", body["measured_at"],
              "--model", body["model"]])
    return json.loads(capsys.readouterr().out)


def _events(client):
    response = client.get("/api/v1/team-events", params={"group": "launch"})
    assert response.status_code == 200
    return [event for event in response.json() if event["type"].startswith("plan.delegation_")]


def _report(entry, services, client, capsys, proposal_id, body):
    if entry == "python":
        return services.plan_autoadvance.report_orchestrator_context(proposal_id, **body)
    if entry == "http":
        response = client.post(f"/api/v1/plan-proposals/{proposal_id}/orchestrator-context", json=body)
        assert response.status_code == 200
        return response.json()
    return _cli(capsys, proposal_id, body)


def _expected(proposal_id, used, decision, emitted, requires_human_decision):
    return {"proposal_id": proposal_id, "group_id": "launch", "orchestrator_session": "parent-session",
            "evaluated": True, "threshold": 0.55, "used_ratio": used / 550_000, "decision": decision,
            "emitted": emitted, "requires_human_decision": requires_human_decision}


def _without_seq(result):
    assert isinstance(result.pop("event_seq"), int)
    return result


def test_python_http_cli_threshold_dedup_rearm_and_readback(env, capsys):
    services, client, proposal_id, calls = env
    base = f"/api/v1/plan-proposals/{proposal_id}/orchestrator-context"
    now = datetime.now(timezone.utc)
    stamps = [(now - timedelta(seconds=seconds)).isoformat() for seconds in (600, 500, 400, 300, 200)]
    low = _body(87_000, stamps[0])
    direct = services.plan_autoadvance.report_orchestrator_context(proposal_id, **low)
    response = client.post(base, json=low)
    assert response.status_code == 200 and response.json() == direct
    assert _cli(capsys, proposal_id, low) == direct
    assert direct["decision"] == "below_threshold" and direct["emitted"] is False
    assert direct["requires_human_decision"] is False and _events(client) == []

    middle = _body(280_000, stamps[1])
    direct = services.plan_autoadvance.report_orchestrator_context(proposal_id, **middle)
    assert client.post(base, json=middle).json() == direct
    assert _cli(capsys, proposal_id, middle) == direct
    assert direct["decision"] == "below_threshold" and _events(client) == []

    high = _body(318_000, stamps[2])
    direct = services.plan_autoadvance.report_orchestrator_context(proposal_id, **high)
    assert direct["decision"] == "proposed" and direct["emitted"] is True
    assert direct["requires_human_decision"] is True
    for result in (client.post(base, json=high).json(), _cli(capsys, proposal_id, high)):
        assert result["decision"] == "suppressed_duplicate"
        assert result["requires_human_decision"] is True and result["emitted"] is False
    assert len(_events(client)) == 1
    assert _events(client)[0]["payload"]["requires_human_decision"] is True
    cli.main(["team-events", "--group", "launch"])
    assert _events(client)[0] in json.loads(capsys.readouterr().out)

    rearmer = _body(280_000, stamps[4])
    result = client.post(base, json=rearmer).json()
    assert result["decision"] == "below_threshold" and result["emitted"] is True
    assert result["requires_human_decision"] is False
    assert len(_events(client)) == 2
    assert _events(client)[-1]["type"] == "plan.delegation_rearmed"
    assert services.tasks.list_tasks(group_id="launch") == []
    assert services.runs.list() == [] and calls == []


@pytest.mark.parametrize("entry", ["python", "http", "cli"])
def test_every_entry_emits_one_advisory_without_execution(env, capsys, entry):
    services, client, proposal_id, calls = env
    body = _body(318_000, datetime.now(timezone.utc).isoformat())
    result = _report(entry, services, client, capsys, proposal_id, body)
    assert _without_seq(result) == _expected(proposal_id, 318_000, "proposed", True, True)
    again = _report(entry, services, client, capsys, proposal_id, body)
    assert again == {**_expected(proposal_id, 318_000, "suppressed_duplicate", False, True), "event_seq": None}
    assert len(_events(client)) == 1
    assert _events(client)[0]["type"] == "plan.delegation_proposed"
    assert services.tasks.list_tasks(group_id="launch") == []
    assert services.runs.list() == [] and calls == []


@pytest.mark.parametrize("entry", ["python", "http", "cli"])
def test_every_entry_rearms_and_team_events_show_it(env, capsys, entry):
    services, client, proposal_id, calls = env
    now = datetime.now(timezone.utc)
    services.plan_autoadvance.report_orchestrator_context(
        proposal_id, **_body(318_000, (now - timedelta(seconds=300)).isoformat()))
    low = _body(87_000, (now - timedelta(seconds=200)).isoformat())
    result = _report(entry, services, client, capsys, proposal_id, low)
    assert _without_seq(result) == _expected(proposal_id, 87_000, "below_threshold", True, False)
    assert [event["type"] for event in _events(client)] == ["plan.delegation_proposed", "plan.delegation_rearmed"]
    cli.main(["team-events", "--group", "launch"])
    assert _events(client)[-1] in json.loads(capsys.readouterr().out)
    assert services.tasks.list_tasks(group_id="launch") == []
    assert services.runs.list() == [] and calls == []


def test_an_approved_plan_gets_no_new_task_run_or_approval(env, capsys, monkeypatch):
    services, client, proposal_id, calls = env
    services.plan_proposals.approve(proposal_id, actor="user:operator", channel="python", expected_revision=1)

    def state():
        return (services.tasks.list_tasks(group_id="launch"), services.runs.list(), list(calls),
                services.plan_proposals.get(proposal_id)["status"])

    before = state()
    assert before[0] and before[3] == "approved"     # the approved plan already has its tasks
    spied = []
    for owner, name in ((services.tasks, "create_task"), (services.runs, "create"),
                        (services.plan_proposals, "approve"), (services.plan_proposals, "advance")):
        monkeypatch.setattr(owner, name, lambda *args, _name=name, **kwargs: spied.append(_name))
    body = _body(318_000, datetime.now(timezone.utc).isoformat())
    assert _report("http", services, client, capsys, proposal_id, body)["decision"] == "proposed"
    assert _report("cli", services, client, capsys, proposal_id, body)["decision"] == "suppressed_duplicate"
    assert state() == before and spied == []


@pytest.mark.parametrize("change", [
    {"used_tokens": True}, {"window_tokens": False}, {"used_tokens": float("nan")},
    {"scope": "task"}, {"scope": "group"}, {"source": "task_context"},
    {"window_tokens": 0}, {"used_tokens": -1}, {"orchestrator_session": ""},
    {"unknown": 1}, {"used_tokens": "318000"}, {"window_tokens": "550000"}, {"used_tokens": 318_000.5},
    {"used_tokens": 600_000}, {"orchestrator_session": "   "}, {"measured_at": 1_700_000_000},
    {"measured_at": "2026-01-01T00:00:00"}, {"model": ""},
    {"now": "2000-01-01T00:00:00+00:00"}, {"cooldown_seconds": 0},
])
def test_http_rejects_invalid_measurements_without_events(env, change):
    _, client, proposal_id, calls = env
    body = _body(318_000, datetime.now(timezone.utc).isoformat())
    body.update(change)
    response = client.post(f"/api/v1/plan-proposals/{proposal_id}/orchestrator-context",
                           content=json.dumps(body), headers={"content-type": "application/json"})
    assert response.status_code == 422 and response.json()["detail"]["code"] == "invalid_request"
    assert _events(client) == [] and calls == []


def test_required_fields_stale_unknown_and_rejected(env, capsys):
    services, client, proposal_id, calls = env
    base = f"/api/v1/plan-proposals/{proposal_id}/orchestrator-context"
    fresh = _body(318_000, datetime.now(timezone.utc).isoformat())
    for field in ("scope", "source", "measured_at"):
        body = fresh.copy(); del body[field]
        assert client.post(base, json=body).status_code == 422
    stale = _body(318_000, (datetime.now(timezone.utc) - timedelta(seconds=901)).isoformat())
    assert client.post(base, json=stale).status_code == 422
    missing = client.post("/api/v1/plan-proposals/plp-missing/orchestrator-context", json=fresh)
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "not_found"
    with pytest.raises(SystemExit) as exc:
        _cli(capsys, "plp-missing", fresh)
    assert exc.value.code != 0 and "HTTP 404" in capsys.readouterr().err
    services.plan_proposals.reject(proposal_id, actor="user:operator", channel="python", note="Later")
    rejected = client.post(base, json=fresh)
    assert rejected.status_code == 409 and rejected.json()["detail"]["code"] == "invalid_state"
    for args in (["plan", "context-report", proposal_id],
                 ["plan", "context-report", proposal_id, "--used-tokens", "318000",
                  "--window-tokens", "550000", "--session", "parent-session",
                  "--measured-at", fresh["measured_at"]],
                 ["plan", "context-report", proposal_id, "--used-tokens", "318000",
                  "--window-tokens", "550000", "--source", "manual", "--session", "parent-session"],
                 ["plan", "context-report", proposal_id, "--used-tokens", "318000",
                  "--window-tokens", "550000", "--source", "manual", "--session", "parent-session",
                  "--measured-at", fresh["measured_at"]]):
        with pytest.raises(SystemExit) as exc:
            cli.main(args)
        assert exc.value.code != 0
        capsys.readouterr()
    assert _events(client) == [] and calls == []


@pytest.mark.parametrize("field,value", [
    ("--used-tokens", "-1"), ("--window-tokens", "0"),
    ("--source", "task_context"), ("--session", ""),
    ("--measured-at", "2000-01-01T00:00:00Z"),
])
def test_cli_rejects_invalid_values_without_events(env, capsys, field, value):
    _, client, proposal_id, calls = env
    body = _body(318_000, datetime.now(timezone.utc).isoformat())
    args = ["plan", "context-report", proposal_id, "--used-tokens", "318000",
            "--window-tokens", "550000", "--source", "manual", "--session", "parent-session",
            "--measured-at", body["measured_at"]]
    args[args.index(field) + 1] = value
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code != 0
    capsys.readouterr()
    assert _events(client) == [] and calls == []


def test_entries_keep_the_service_catalog_and_hide_test_hooks():
    import argparse
    from typing import get_args

    from multiagent.api import OrchestratorContextReport
    from multiagent.services.availability import ORCHESTRATOR_SOURCE_CHOICES, ORCHESTRATOR_SOURCES

    fields = OrchestratorContextReport.model_fields
    assert set(get_args(fields["source"].annotation)) == ORCHESTRATOR_SOURCES
    assert get_args(fields["source"].annotation) == ORCHESTRATOR_SOURCE_CHOICES
    schema_sources = OrchestratorContextReport.model_json_schema()["properties"]["source"]["enum"]
    assert tuple(schema_sources) == ORCHESTRATOR_SOURCE_CHOICES
    assert not {"now", "cooldown_seconds"} & fields.keys()
    plan = next(action for action in cli.build_parser()._actions
                if isinstance(action, argparse._SubParsersAction)).choices["plan"]
    report = next(action for action in plan._actions
                  if isinstance(action, argparse._SubParsersAction)).choices["context-report"]
    options = {option: action for action in report._actions for option in action.option_strings}
    assert set(options["--source"].choices) == ORCHESTRATOR_SOURCES
    assert options["--source"].choices is ORCHESTRATOR_SOURCE_CHOICES
    assert not {"--scope", "--now", "--cooldown-seconds"} & options.keys()
    assert all(options[name].required and options[name].default is None
               for name in ("--used-tokens", "--window-tokens", "--source", "--session", "--measured-at"))


def test_api_and_cli_do_not_copy_source_catalog_literals():
    import ast
    from pathlib import Path

    from multiagent.services.availability import ORCHESTRATOR_SOURCES

    root = Path(__file__).resolve().parents[1]
    api_tree = ast.parse((root / "multiagent" / "api.py").read_text(encoding="utf-8"))
    report = next(node for node in api_tree.body
                  if isinstance(node, ast.ClassDef) and node.name == "OrchestratorContextReport")
    source = next(node for node in report.body
                  if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                  and node.target.id == "source")

    cli_tree = ast.parse((root / "multiagent" / "cli.py").read_text(encoding="utf-8"))
    source_option = next(node for node in ast.walk(cli_tree)
                         if isinstance(node, ast.Call) and node.args
                         and isinstance(node.args[0], ast.Constant) and node.args[0].value == "--source"
                         and any(keyword.arg == "choices" for keyword in node.keywords))
    choices = next(keyword.value for keyword in source_option.keywords if keyword.arg == "choices")

    for node in (source.annotation, choices):
        assert not {child.value for child in ast.walk(node)
                    if isinstance(child, ast.Constant) and isinstance(child.value, str)} & ORCHESTRATOR_SOURCES
