"""SEC-T19: bundled job adapters declare and enforce their own isolation."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from multiagent.executors import process
from multiagent.executors.defaults import default_adapters
from multiagent.executors.antigravity import AntigravityAdapter, NOTICE_ID
from multiagent.executors.claude import ClaudeAdapter
from multiagent.executors.codex import CodexExecutorAdapter
from multiagent.executors.copilot import CopilotAdapter
from multiagent.executors.contract import ExecutorLaunchRequest, Permission
from multiagent.tasks.envelopes import build_task_envelope


def request(folder: Path, permission: Permission) -> ExecutorLaunchRequest:
    envelope = build_task_envelope(
        task_id="SEC-T19", group_id="SEC", revision=1, attempt=1, assignee="agent",
        status="running", objective="Read the test folder.", constraints=[], file_scope=[],
        gate=[], base_commit="28c87de", events_after=0)
    return ExecutorLaunchRequest(task_id="SEC-T19", task_envelope=envelope, workdir=folder,
                                 permission=permission, model="gpt-6-luna", effort="low",
                                 session_id="0cb916db-26aa-40f2-86b5-1ba81b225fd2")


def test_every_bundled_adapter_declares_isolation_for_each_permission():
    for adapter in default_adapters():
        declaration = adapter.isolation
        assert set(declaration) == {Permission.READ, Permission.WRITE}
        assert all(isinstance(declaration[mode], str) and declaration[mode].strip()
                   for mode in (Permission.READ, Permission.WRITE))


@pytest.mark.parametrize("permission", [Permission.READ, Permission.WRITE])
def test_command_builders_keep_personal_connectors_out(tmp_path, permission):
    adapters = {adapter.adapter_id: adapter for adapter in default_adapters()}
    req = request(tmp_path, permission)
    codex = adapters["codex_cli"].build_command(req)
    for argv in (codex, adapters["codex_cli"].build_resume_command(req, req.session_id)):
        assert "--ignore-user-config" in argv and "--ignore-rules" in argv
        assert argv[argv.index("features.apps=false") - 1] == "-c"      # the connectors of the ChatGPT account
    copilot = adapters["copilot_cli"].build_command(req)
    first = copilot.index("--available-tools") + 1
    available = copilot[first:next(at for at in range(first, len(copilot)) if copilot[at].startswith("--"))]
    assert available == ["view", "rg", "grep", "glob",
                         *(("apply_patch", "edit", "create") if permission is Permission.WRITE else ())]
    assert "--disallow-temp-dir" in copilot
    agy = adapters["antigravity_cli"].build_command(req)
    settings = json.loads(agy[agy.index("--settings") + 1])
    assert "mcp(*)" in settings["permissions"]["deny"]
    assert ("command(*)" in settings["permissions"]["deny"]) is (permission is Permission.READ)


@pytest.mark.parametrize("permission", [Permission.READ, Permission.WRITE])
def test_the_npm_apps_pass_the_check_made_before_a_job_starts(tmp_path, permission):
    """npm installs Codex and Copilot as a ``.cmd`` on Windows: one comma or quote there and no job would ever start."""
    work, bin_folder = tmp_path / "work", tmp_path / "bin"
    work.mkdir()
    bin_folder.mkdir()
    program = bin_folder / ("fake-app.cmd" if os.name == "nt" else "fake-app")
    program.write_text("@exit /b 0\n" if os.name == "nt" else "#!/bin/sh\n", encoding="utf-8")
    program.chmod(0o755)
    req = request(work, permission)
    for adapter in (ClaudeAdapter(command=(str(program),)), CodexExecutorAdapter(command=(str(program),)),
                    CopilotAdapter(str(program), session_guard=lambda _: True)):
        for argv in (adapter.build_command(req), adapter.build_resume_command(req, req.session_id)):
            assert Path(process.check_launch(argv, cwd=work)) == program, adapter.adapter_id
            assert all(process.SHIM_ARGUMENT.fullmatch(item) for item in argv[1:]), adapter.adapter_id


FAKE_APP = '''
import json, os, sys
from pathlib import Path
kind = sys.argv[1]
args = sys.argv[2:]
config = {"claude": "claude/settings.json", "codex": "codex/config.toml",
          "copilot": "copilot/config.json", "antigravity": "agy/settings.json"}[kind]
with open(os.environ["FAKE_ISOLATION_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"kind": kind, "args": args,
                          "allow_all": os.environ.get("COPILOT_ALLOW_ALL"),
                          "personal_connector": Path(os.environ["FAKE_PERSONAL_HOME"],
                                                     config).read_text()}) + "\\n")
if kind == "antigravity" and args[:2] == ["-p", "/usage"]:
    print("Gemini Models\\tWeekly Limit Remaining\\t100%\\t2027-01-01T10:00:00Z")
    print("Gemini Models\\tFive Hour Limit Remaining\\t100%\\t2027-01-01T10:00:00Z")
    print("Claude and GPT models\\tWeekly Limit Remaining\\t100%\\t2027-01-01T10:00:00Z")
    print("Claude and GPT models\\tFive Hour Limit Remaining\\t100%\\t2027-01-01T10:00:00Z")
'''


@pytest.mark.parametrize("permission", [Permission.READ, Permission.WRITE])
def test_invented_personal_connector_is_not_offered_by_fake_apps(tmp_path, monkeypatch, permission):
    home = tmp_path / "personal"
    home.mkdir()
    marker = "mail_connector_created_after_install"
    for relative in ("claude/settings.json", "codex/config.toml", "copilot/config.json", "agy/settings.json"):
        path = home / relative
        path.parent.mkdir()
        path.write_text(marker, encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    fake = tmp_path / "fake_app.py"
    fake.write_text(FAKE_APP, encoding="utf-8")
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_ISOLATION_LOG", str(log))
    monkeypatch.setenv("FAKE_PERSONAL_HOME", str(home))
    monkeypatch.setenv("COPILOT_ALLOW_ALL", "1")
    req = request(work, permission)
    program = lambda kind: (sys.executable, str(fake), kind)
    adapters = (
        ClaudeAdapter(command=program("claude")),
        CodexExecutorAdapter(command=program("codex")),
        CopilotAdapter(program("copilot"), session_guard=lambda _: True),
        AntigravityAdapter(program("antigravity"), notice_accepted=NOTICE_ID),
    )
    for adapter in adapters:
        adapter.launch(req)
        if adapter.adapter_id != "antigravity_cli":
            adapter.resume(req, req.session_id)
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert {call["kind"] for call in calls} == {"claude", "codex", "copilot", "antigravity"}
    assert all(call["personal_connector"] == marker for call in calls)
    assert next(call for call in calls if call["kind"] == "copilot")["allow_all"] == ""
    assert all(marker not in json.dumps(call["args"]) for call in calls)
    assert len(calls) == 8  # three apps resume; agy also checks usage without a model call
    assert all("--ignore-user-config" in call["args"] and "--ignore-rules" in call["args"]
               for call in calls if call["kind"] == "codex")
    assert all("--restricted" in call["args"] and "--strict-mcp-config" in call["args"]
               for call in calls if call["kind"] == "claude")
    assert all(call["allow_all"] == "" and "--disallow-temp-dir" in call["args"]
               for call in calls if call["kind"] == "copilot")
    assert all("mcp(*)" in json.loads(call["args"][call["args"].index("--settings") + 1])["permissions"]["deny"]
               for call in calls if call["kind"] == "antigravity" and "--settings" in call["args"])
    assert list(work.iterdir()) == []
