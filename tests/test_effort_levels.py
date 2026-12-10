# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T20a: the effort levels an app lists in its own ``--help``, read by a pure reader behind a deterministic gate.

Every help text here is invented for the test (the shape of a commander or clap help). No CLI runs: the services test
replaces ``process.run`` and ``process.resolve_executable`` with doubles, and no model proposes anything.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from multiagent.adapters.fake import FakeAdapter
from multiagent.config import Settings
from multiagent.executors import codex, copilot, effort_levels, process
from multiagent.services import ApplicationServices
from multiagent.setup import detect as detect_module

SEVEN = ("none", "minimal", "low", "medium", "high", "xhigh", "max")

# A help with the shape of Copilot's: the flag line, its wrapped description and the next flag.
COPILOT_HELP = """Usage: copilot [options] [command]

Options:
  -p, --prompt <text>           Run a prompt without the interactive screen.
  --model <model>               Set the model to use. Choose one of the models of your plan.
  --reasoning-effort <level>    Set the reasoning effort; supported levels depend on the model (possible values:
                                none, minimal, low, medium, high, xhigh, max)
  --color <when>                Colour the output (possible values: auto, always, never)
  -h, --help                    Display help for command
"""


def read(text, flags=("--effort", "--reasoning-effort"), accepted=None, propose=None):
    return effort_levels.read_help_levels(text, flags, accepted, propose)


# --- criterion 1: the listed levels, in their order -------------------------------------------------------------------------

def test_the_seven_listed_levels_come_back_in_the_order_of_the_help():
    assert effort_levels.levels_from_help(COPILOT_HELP, ("--effort", "--reasoning-effort")) == SEVEN
    assert effort_levels.levels_from_help(COPILOT_HELP, ("--effort", "--reasoning-effort"), accepted=SEVEN) == SEVEN
    reading = read(COPILOT_HELP, accepted=copilot.EFFORT_LEVELS)
    assert reading.levels == SEVEN and reading.outcome == "listed_in_help"


@pytest.mark.parametrize("block", [
    '  --effort <level>  Reasoning effort (choices: "low", "medium", "high", default: "medium")\n',
    "  --effort <level>\n          Reasoning effort\n\n          [possible values: low, medium, high]\n",
    "  --effort <level>  Reasoning effort, one of low, medium or high.\n",
    "  --effort <level>  Reasoning effort {low,medium,high}\n",
    "  --effort <level>  Reasoning effort (low|medium|high)\n",
    "  --effort <LEVEL>\n          Reasoning effort\n\n          Possible values:\n          - low: Fast\n          - medium\n          - high: Slow\n",
])
def test_the_usual_list_markers_are_read(block):
    text = "Options:\n" + block + "  --next  Another option (possible values: alpha, beta)\n"
    assert effort_levels.levels_from_help(text, ("--effort",)) == ("low", "medium", "high")


# --- criterion 2: a level that is not written in the flag's block never passes ----------------------------------------------

def test_an_invented_level_never_passes_even_when_the_proposer_returns_it():
    proposed = lambda block: ["turbo", "low", "high"]                                 # noqa: E731 - a fake proposer
    assert effort_levels.levels_from_help(COPILOT_HELP, ("--reasoning-effort",), propose=proposed) == ("low", "high")
    assert effort_levels.levels_from_help(COPILOT_HELP, ("--reasoning-effort",),
                                          propose=lambda block: ["turbo"]) == ()


def test_the_proposer_only_sees_the_block_of_the_flag_and_a_failing_one_keeps_nothing():
    seen = []
    effort_levels.levels_from_help(COPILOT_HELP, ("--reasoning-effort",), propose=lambda block: seen.append(block) or [])
    assert len(seen) == 1 and "xhigh" in seen[0] and "--color" not in seen[0] and "--model" not in seen[0]

    def broken(block):
        raise RuntimeError("synthetic failure")

    assert read(COPILOT_HELP, propose=broken).levels == () and read(COPILOT_HELP, propose=broken).outcome == "help_unreadable"


# --- criterion 3: a level written elsewhere in the help does not pass --------------------------------------------------------

def test_a_level_outside_the_flag_block_does_not_pass():
    text = COPILOT_HELP.replace("none, minimal, low, medium, high, xhigh, max", "low, medium, high")
    assert effort_levels.levels_from_help(text, ("--reasoning-effort",), propose=lambda block: ["always", "low"]) == ("low",)
    assert "always" not in effort_levels.levels_from_help(text, ("--reasoning-effort",))
    assert effort_levels.levels_from_help(text, ("--reasoning-effort",)) == ("low", "medium", "high")


# --- criterion 4: a closed list keeps out a literal level it does not have --------------------------------------------------

def test_a_closed_list_keeps_out_a_level_the_adapter_does_not_accept():
    text = COPILOT_HELP.replace("xhigh, max)", "xhigh, max, ultra)")
    assert "ultra" in effort_levels.levels_from_help(text, ("--reasoning-effort",))       # without the list it is literal
    assert effort_levels.levels_from_help(text, copilot.EFFORT_HELP_FLAGS, accepted=copilot.EFFORT_LEVELS) == SEVEN


# --- the gate and the outcomes ----------------------------------------------------------------------------------------------

def test_more_than_twelve_levels_keep_none():
    many = ", ".join(f"level{index}" for index in range(13))
    reading = read(f"  --effort <level>  Effort (possible values: {many})\n")
    assert reading.levels == () and reading.outcome == "help_unreadable"
    twelve = ", ".join(f"level{index}" for index in range(12))
    assert len(read(f"  --effort <level>  Effort (possible values: {twelve})\n").levels) == 12


def test_the_level_shape_is_checked_and_whole_words_only():
    text = "  --effort <level>  Effort (possible values: Low, x high, high, very_long_level_name_that_is_far_too_long_for_one)\n"
    assert effort_levels.levels_from_help(text, ("--effort",)) == ("high",)
    # «high» is written only inside «xhigh»: not a whole word, so a proposer cannot slip it in
    assert effort_levels.levels_from_help("  --effort <level>  Effort (possible values: xhigh, max)\n", ("--effort",),
                                          propose=lambda block: ["high", "max"]) == ("max",)


@pytest.mark.parametrize("text, outcome", [
    ("Usage: codex [options]\n  -m, --model <MODEL>  Model\n  -c, --config <key=value>  Override a setting\n", "none_found"),
    ("  --effort <level>  Set the effort for the run\n", "none_found"),
    ("", "help_unreadable"),
    (None, "help_unreadable"),
    ("\x00" * 10, "help_unreadable"),
])
def test_no_flag_or_no_list_is_none_found_and_no_text_is_unreadable(text, outcome):
    reading = read(text, flags=("--effort", "model_reasoning_effort"))
    assert reading.levels == () and reading.outcome == outcome


def test_colour_codes_and_crlf_do_not_change_the_reading():
    coloured = COPILOT_HELP.replace("--reasoning-effort", "\x1b[1m--reasoning-effort\x1b[0m").replace("\n", "\r\n")
    assert effort_levels.levels_from_help(coloured, ("--reasoning-effort",)) == SEVEN


def test_a_non_dash_flag_starts_its_block_on_the_line_that_names_it():
    text = ("  -c, --config <key=value>\n          Override a setting, for example\n"
            "          model_reasoning_effort (one of low, medium, high)\n  -i, --image <FILE>\n")
    assert effort_levels.levels_from_help(text, codex.EFFORT_HELP_FLAGS) == ("low", "medium", "high")


# --- where each adapter says to look -----------------------------------------------------------------------------------------

def test_the_adapters_that_pass_the_effort_say_where_their_help_names_it():
    assert copilot.EFFORT_HELP_FLAGS == ("--effort", "--reasoning-effort")
    assert codex.EFFORT_HELP_FLAGS == ("model_reasoning_effort",)
    source = effort_levels.help_source("copilot")
    assert source.flags == copilot.EFFORT_HELP_FLAGS and source.accepted == copilot.EFFORT_LEVELS
    assert effort_levels.help_source("codex").flags == codex.EFFORT_HELP_FLAGS
    assert effort_levels.help_source("codex").accepted is None
    for app in ("claude", "agy", "codex-acp", "something-new"):
        assert effort_levels.help_source(app) is None, app
    assert effort_levels.help_apps() == ("codex", "copilot")


def test_the_module_is_pure():
    source = Path(effort_levels.__file__).read_text(encoding="utf-8")
    for word in ("subprocess", "socket", "httpx", "urllib", "process.run", "open("):
        assert word not in source, word


def test_a_repeated_candidate_is_looked_up_in_the_block_once(monkeypatch):
    calls = []
    real = effort_levels._names
    monkeypatch.setattr(effort_levels, "_names", lambda block, level: calls.append(level) or real(block, level))
    assert effort_levels.gate(["low", "turbo"] * 500, "levels: low, high") == ["low"]
    assert sorted(calls) == ["low", "turbo"]


# --- criterion 9: the record keeps no help text ------------------------------------------------------------------------------

MARK = "SYNTHETICMARK7Q2Z"


@pytest.fixture
def chain(tmp_path, monkeypatch):
    """Services with the real detection, a double of ``process`` (it starts nothing) and both answers of the person."""
    for name, folder in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local"), ("USERPROFILE", "home"), ("HOME", "home")):
        monkeypatch.setenv(name, str(tmp_path / "profile" / folder))
    binaries, work = tmp_path / "bin", tmp_path / "work"
    binaries.mkdir()
    work.mkdir()
    monkeypatch.chdir(work)
    calls = []
    helps = {"copilot": COPILOT_HELP.replace("Set the reasoning effort;", f"Set the reasoning effort ({MARK});")
                        + f"\nNotes:\n  {MARK} lives here too.\n",
             "codex": f"Usage: codex [options]\n  -c, --config <key=value>  Override a setting ({MARK})\n"}

    def resolve(name, folder):
        if name in detect_module.COMMANDS:
            return str(binaries / name)
        raise process.ProcessLaunchError("missing", "synthetic failure")

    def run(argv, **kwargs):
        calls.append([Path(argv[0]).name, *argv[1:]])
        app, arguments = Path(argv[0]).name, argv[1:]
        text = (helps.get(app, "") if arguments == ["--help"] else "1.0.124" if arguments == ["--version"]
                else '{"loggedIn": true}' if app == "claude" else "Logged in using ChatGPT")
        return SimpleNamespace(stdout_tail=text, stderr_tail="", exit_code=0, timed_out=False, cancelled=False,
                               stdout_truncated=False, stderr_truncated=False)

    monkeypatch.setattr(process, "resolve_executable", resolve)
    monkeypatch.setattr(process, "run", run)
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False, gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings, dry_run=True, adapter_overrides={"ollama": FakeAdapter()})
    services.connections.detector = lambda **kwargs: detect_module.detect(**kwargs, system="Windows")
    services.connections.require_discovery_consent = True
    services.usage.plans = lambda: {"apps": []}
    services.gui_settings.set_app_discovery("accepted")
    services.gui_settings.set_app_help_read("accepted")
    try:
        yield SimpleNamespace(services=services, calls=calls)
    finally:
        services.runs.close()


def all_events(services):
    with services.tasks.store.db.connect() as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM team_events ORDER BY seq")]


def test_the_record_keeps_only_five_keys_and_never_the_help_text(chain):
    chain.services.connections.list()
    events = all_events(chain.services)
    assert MARK not in json.dumps(events, default=str)
    records = [event for event in events if event["type"] == "executor.effort_levels_read"]
    assert sorted(event["ref"] for event in records) == ["codex_cli", "copilot_cli"]
    for event in records:
        payload = json.loads(event["payload_json"])
        assert set(payload) == {"executor_id", "version", "levels", "outcome", "at"}
        assert event["actor"] == "system:connections" and event["task_id"] == "" and event["group_id"] == ""
        assert payload["executor_id"] == event["ref"] and payload["version"] == "1.0.124"
    by_ref = {event["ref"]: json.loads(event["payload_json"]) for event in records}
    assert by_ref["copilot_cli"]["levels"] == list(SEVEN) and by_ref["copilot_cli"]["outcome"] == "listed_in_help"
    assert by_ref["codex_cli"]["levels"] == [] and by_ref["codex_cli"]["outcome"] == "none_found"
    assert sorted(call[0] for call in chain.calls if call[1:] == ["--help"]) == ["codex", "copilot"]


def test_the_same_version_is_read_once_and_the_card_gets_the_levels_without_the_text(chain):
    connections = chain.services.connections
    connections.list()
    connections.check("copilot_cli")
    connections.check("codex_cli")
    assert sum(1 for call in chain.calls if call[1:] == ["--help"]) == 2
    help_read = connections.discovery()["help_read"]
    record = help_read["records"]["copilot"]
    assert record["levels"] == list(SEVEN) and record["version"] == "1.0.124" and record["outcome"] == "listed_in_help"
    assert record["provenance"] == "cli_help" and record["verification"] == "unverified"
    assert MARK not in json.dumps(connections.discovery()) and MARK not in json.dumps(connections.list())
