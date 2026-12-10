"""Human controlled CLI recipe storage."""

from types import SimpleNamespace

import pytest

from multiagent.config import Settings
from multiagent.executors import process
from multiagent.services import ApplicationServices
from multiagent.services.cli_recipes import CliRecipeServices


def test_person_gate_on_every_mutation():
    service = CliRecipeServices(None)
    for actor in ("agent:test", "system:test", "executor:test"):
        with pytest.raises(Exception) as error:
            service.add("Example CLI", actor=actor)
        assert error.value.status == 409
        assert error.value.details["reason"] == "person_required"


@pytest.fixture
def world(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False)
    services = ApplicationServices.create(settings, dry_run=True)
    program = tmp_path / "tools" / "examplecli.exe"
    program.parent.mkdir()
    program.write_bytes(b"fake executable")
    monkeypatch.setattr(process, "run", lambda *args, **kwargs: SimpleNamespace(
        exit_code=0, stdout_tail="run --model MODEL -y\nHELP_ONLY_MARK_3421", stderr_tail="", timed_out=False,
        stdout_truncated=False, stderr_truncated=False))
    yield SimpleNamespace(services=services, recipes=services.cli_recipes, program=program, tmp=tmp_path)
    services.runs.close()


def test_pick_help_save_and_activation(world):
    row = world.recipes.add("Example CLI")
    identifier = row["id"]
    assert not row["valid"]
    with pytest.raises(Exception) as missing:
        world.recipes.edit(identifier, {})
    assert missing.value.details["reason"] == "help_required"
    chosen = world.recipes.pick(identifier, picker=lambda **kwargs: str(world.program))
    assert not chosen["cancelled"]
    help_result = world.recipes.read_help(identifier)
    assert help_result["flags"] == ["--model", "-y"]
    data = {"name": "Example CLI", "argv": ["run", {"if": "model", "args": ["--model", "{model}"]}, "-y"],
            "prompt": "stdin", "permission_args": {"read": [], "write": []},
            "models": {"values": ["example-model"], "source": "person", "provenance": "person_declared",
                       "scope": "cli", "observed_at": "2026-12-10T00:00:00Z"}}
    saved = world.recipes.edit(identifier, data)
    assert saved["valid"] and saved["recipe_sha256"]
    assert any(review["flag"] == "-y" and review["may_skip_confirmations"]
               for review in saved["flag_reviews"])
    assert "run" in world.services.executor_activations.request(identifier)["note"]
    with pytest.raises(Exception) as unapproved:
        world.services.executor_activations.activate(identifier, "missing")
    assert unapproved.value.details["reason"] == "person_required"
    assert "HELP_ONLY_MARK_3421" not in world.recipes._file.read_text(encoding="utf-8")
    events = [item for item in world.services.tasks.events() if item["type"].startswith("cli_recipe.")]
    assert events and all(set(item["payload"]) == {"recipe_id", "channel"} for item in events)
    assert "HELP_ONLY_MARK_3421" not in str(events)


def test_cancel_and_forbidden_program(world):
    identifier = world.recipes.add("Another CLI")["id"]
    assert world.recipes.pick(identifier, picker=lambda **kwargs: None)["cancelled"]
    with pytest.raises(Exception) as denied:
        world.recipes.pick(identifier, picker=lambda **kwargs: str(world.recipes._file))
    assert denied.value.details["reason"] in {"program_invalid", "executable_in_writable_folder"}


def test_every_sensitive_operation_requires_gui_person(world):
    identifier = world.recipes.add("Gated CLI")["id"]
    operations = (
        lambda actor: world.recipes.edit(identifier, {}, actor=actor),
        lambda actor: world.recipes.remove(identifier, actor=actor),
        lambda actor: world.recipes.pick(identifier, actor=actor),
        lambda actor: world.recipes.read_help(identifier, actor=actor),
        lambda actor: world.recipes.draft(identifier, actor=actor),
        lambda actor: world.recipes.check(identifier, actor=actor),
    )
    for actor in ("agent:test", "system:test", "executor:test"):
        for operation in operations:
            with pytest.raises(Exception) as refused:
                operation(actor)
            assert refused.value.status == 409
            assert refused.value.details["reason"] == "person_required"


def test_no_remote_or_cli_recipe_entry_point():
    root = __import__("pathlib").Path(__file__).resolve().parents[1]
    for path in ("multiagent/api.py", "multiagent/cli.py", "multiagent/mcp_server.py"):
        target = root / path
        if target.exists():
            assert "cli_recipes" not in target.read_text(encoding="utf-8")


def test_effort_levels_must_come_from_their_flag_block(world, monkeypatch):
    from multiagent.executors import process

    monkeypatch.setattr(process, "run", lambda *args, **kwargs: SimpleNamespace(
        exit_code=0, stdout_tail="run\n  --model MODEL\n  --effort EFFORT  possible values: low, high\n"
                                      "  --other ultra  unrelated\n", stderr_tail="", timed_out=False,
        stdout_truncated=False, stderr_truncated=False))
    identifier = world.recipes.add("Effort CLI")["id"]
    world.recipes.pick(identifier, picker=lambda **kwargs: str(world.program))
    world.recipes.read_help(identifier)
    body = {"name": "Effort CLI", "argv": ["run", {"if": "model", "args": ["--model", "{model}"]},
                                          {"if": "effort", "args": ["--effort", "{effort}"]}],
            "prompt": "stdin", "permission_args": {"read": [], "write": []},
            "models": {"values": ["example-model"]}, "efforts": {"values": ["ultra"]}}
    with pytest.raises(Exception) as invalid:
        world.recipes.edit(identifier, body)
    assert invalid.value.details["reason"] == "effort_not_in_help"
    body["efforts"] = {"values": ["low"]}
    assert world.recipes.edit(identifier, body)["efforts"]["values"] == ["low"]


@pytest.mark.parametrize("oversized,timed_out", [(True, False), (False, True)])
def test_unreadable_help_is_not_cached(world, monkeypatch, oversized, timed_out):
    from multiagent.executors import process

    identifier = world.recipes.add("Unreadable CLI")["id"]
    world.recipes.pick(identifier, picker=lambda **kwargs: str(world.program))
    output = "x" * 65537 if oversized else "partial"
    monkeypatch.setattr(process, "run", lambda *args, **kwargs: SimpleNamespace(
        exit_code=0, stdout_tail=output, stderr_tail="", timed_out=timed_out,
        stdout_truncated=False, stderr_truncated=False))
    with pytest.raises(Exception) as unreadable:
        world.recipes.read_help(identifier)
    assert unreadable.value.details["reason"] == "help_unreadable"
    assert identifier not in world.recipes._help


def test_help_review_marks_broad_tool_permission(world, monkeypatch):
    from multiagent.executors import process

    monkeypatch.setattr(process, "run", lambda *args, **kwargs: SimpleNamespace(
        exit_code=0, stdout_tail="run --model MODEL\n--allow-tool shell  Run shell commands\n",
        stderr_tail="", timed_out=False, stdout_truncated=False, stderr_truncated=False))
    identifier = world.recipes.add("Tool CLI")["id"]
    world.recipes.pick(identifier, picker=lambda **kwargs: str(world.program))
    world.recipes.read_help(identifier)
    saved = world.recipes.edit(identifier, {
        "name": "Tool CLI", "argv": ["run", {"if": "model", "args": ["--model", "{model}"]}],
        "prompt": "stdin", "permission_args": {"read": ["--allow-tool", "shell"], "write": []},
        "models": {"values": ["example-model"]},
    })
    assert any(item["flag"] == "--allow-tool" and item["may_skip_confirmations"]
               for item in saved["flag_reviews"])


def test_subcommand_help_requires_main_help_and_check_repeats_both(world, monkeypatch):
    from multiagent.executors import process

    calls = []
    def fake_run(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(exit_code=0, stdout_tail="run --model MODEL" if len(argv) == 2
                               else "run --model MODEL --extra", stderr_tail="", timed_out=False,
                               stdout_truncated=False, stderr_truncated=False)
    monkeypatch.setattr(process, "run", fake_run)
    identifier = world.recipes.add("Subcommand CLI")["id"]
    world.recipes.pick(identifier, picker=lambda **kwargs: str(world.program))
    with pytest.raises(Exception) as missing:
        world.recipes.read_help(identifier, subcommand="run")
    assert missing.value.details["reason"] == "help_required"
    world.recipes.read_help(identifier)
    world.recipes.read_help(identifier, subcommand="run")
    world.recipes.edit(identifier, {"name": "Subcommand CLI",
                                    "argv": ["run", {"if": "model", "args": ["--model", "{model}"]}],
                                    "prompt": "stdin", "permission_args": {"read": [], "write": []},
                                    "models": {"values": ["example-model"]}})
    before = len(calls)
    world.recipes.check(identifier)
    assert len(calls) == before + 2
