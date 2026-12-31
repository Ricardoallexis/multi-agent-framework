# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""MOD-T10: the models each installed app offers are read from the app itself, once a day, and remembered.

The answers of the apps are synthetic (their shape is the real one). No program is started: ``process`` is a double that counts
every command, so a test also proves what was NOT run."""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from multiagent.executors import process
from multiagent.executors.contract import ExecutorLaunchRequest
from multiagent.executors.copilot import CopilotAdapter, CopilotAdapterError
from multiagent.executors.selection import model_exclusions
from multiagent.gui import STATIC_DIR
from multiagent.gui.composer_options_api import composer_executor_options, composer_options, live_app_models
from multiagent.services import app_models
from multiagent.services import connections as connections_module
from multiagent.services import usage as usage_module
from multiagent.services.app_draft import AppDraftServices
from multiagent.services.app_models import FILE_NAME, READERS, AppModels, ModelList, Reader, order_models
from multiagent.services.errors import ServiceError
from multiagent.sessions import live_quota
from tests.test_exa_t27 import Handle, _list_reply, _row
from tests.test_executor_services import copilot_out
from tests.test_gui_executor_launch import EXECUTOR_IDS, GuiWorld, launch_body, post_launch
from tests.test_model_privacy import copilot_request, privacy

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
START = datetime(2026, 12, 31, 9, 0, tzinfo=timezone.utc)
REFRESH = "/gui/api/connections/models/refresh"
COPILOT, AGY, CODEX = "copilot_cli", "antigravity_cli", "codex_cli"

# --- the answers of the apps ----------------------------------------------------------------------------------------------

CLAUDE_IN_COPILOT = ["claude-haiku-5", "claude-opus-5", "claude-opus-5.5", "claude-sonnet-5", "claude-sonnet-5.5"]
USABLE_IN_COPILOT = ["gemini-4-argon", "gemini-4-carbon", "gemini-4-neon", "gpt-6-codex", "gpt-6-luna", "gpt-6-sol", "gpt-6.1-luna",
                     "gpt-6.1-sol", "grok-5-code", "kimi-k4", "mai-code-2"]
RETIRED_IN_COPILOT = ["gemini-3.8-flash", "kimi-k3", "mai-code-1.1-flash"]          # the catalog still remembers them


def copilot_row(model, levels=("low", "medium", "high", "xhigh"), **more):
    row = {"id": model, "name": "SECRET", "capabilities": {"limits": {"max_prompt_tokens": 1}}, "billing": {"multiplier": 1}, **more}
    return {**row, "supportedReasoningEfforts": list(levels)} if levels else row


COPILOT_ROWS = [copilot_row("auto", ()), *(copilot_row(name) for name in CLAUDE_IN_COPILOT), *(copilot_row(name) for name in USABLE_IN_COPILOT)]


def framed(*messages):
    parts = [json.dumps(message).encode() for message in messages]
    return b"".join(b"Content-Length: %d\r\n\r\n%s" % (len(part), part) for part in parts)


def copilot_wire(rows):
    return framed({"jsonrpc": "2.0", "method": "log", "params": {"text": "SECRET"}}, {"jsonrpc": "2.0", "id": 1, "result": {"models": rows}})


def family(base, *levels):
    return [f"{base}-{level}" for level in levels]


AGY_KEPT = [*family("gemini-4-hydrogen", "low", "medium", "high", "xhigh"), *family("claude-opus-5-5", "low", "medium", "high"),
            *family("claude-sonnet-5-5", "low", "medium", "high")]
AGY_NEW = [*family("gemini-4-neon", "low", "medium", "high", "xhigh"), *family("gemini-4-carbon", "low", "medium", "high"),
           *family("gemini-helium", "low", "medium", "high", "xhigh"), "gemini-pro-orchestrator", "gemini-pro-orchestrator-neon"]
AGY_MODELS = sorted([*AGY_KEPT, *AGY_NEW])                   # the app gives them by name: a Claude one comes first
AGY_GONE = sorted([*family("gemini-4-argon", "low", "medium", "high"), *family("gemini-3.8-flash", "low", "medium", "high"),
                   "gemini-pro-orchestrator-g1-pro", "gpt-oss-120b-medium"])


def agy_text(models):
    return "".join(f"{name}\t{name.title()} SECRET\n" for name in models)


CODEX_ROWS = [_row("gpt-7-big"), _row("gpt-7-small", isDefault=True), _row("gpt-6.1-sol")]


# --- what each app says ---------------------------------------------------------------------------------------------------

def test_copilot_gives_its_eleven_models_and_the_five_of_claude_and_never_auto():
    models, reason = live_quota.parse_copilot_models(copilot_wire(COPILOT_ROWS))
    assert reason is None and len(models) == 16 and "auto" not in models
    assert [name for name in models if name not in CLAUDE_IN_COPILOT] == USABLE_IN_COPILOT
    assert models["gpt-6-luna"] == ("low", "medium", "high", "xhigh") and "SECRET" not in repr(models)


def test_a_model_the_account_has_disabled_and_a_name_with_no_valid_shape_are_not_offered():
    rows = [copilot_row("gpt-6-luna", policy={"state": "enabled"}), copilot_row("off-one", policy={"state": "disabled"}),
            copilot_row("plain-one", ()), copilot_row("two words"), copilot_row("../up"), copilot_row(7), None, "text",
            copilot_row("odd-levels", ("low", "HIGH level")), copilot_row("gpt-6-luna", ("max",))]
    models, reason = live_quota.parse_copilot_models(copilot_wire(rows))
    assert reason is None and models == {"gpt-6-luna": ("low", "medium", "high", "xhigh"), "plain-one": (), "odd-levels": ()}


@pytest.mark.parametrize("raw, reason", [
    (b"", "unreadable"), (b"text", "unreadable"), (copilot_wire(COPILOT_ROWS)[:-9], "unreadable"),
    (copilot_wire("text"), "unreadable"), (copilot_wire([]), "empty"), (copilot_wire([copilot_row("auto")]), "empty"),
    (framed({"jsonrpc": "2.0", "id": 1, "error": {"code": 1, "message": "SECRET"}}), "unreadable")])
def test_an_answer_of_copilot_that_says_nothing_gives_a_reason_and_no_models(raw, reason):
    assert live_quota.parse_copilot_models(raw) == ({}, reason)


def test_the_answer_of_copilot_may_be_larger_than_the_one_of_its_quota_but_not_endless():
    padded = [copilot_row(name, description="x" * 8000) for name in USABLE_IN_COPILOT]
    raw = copilot_wire(padded)
    assert len(raw) > live_quota.MAX_OUTPUT_BYTES and list(live_quota.parse_copilot_models(raw)[0]) == USABLE_IN_COPILOT
    assert live_quota.parse_copilot_models(b"x" * (live_quota.MODELS_OUTPUT_BYTES + 1)) == ({}, "oversized")


def test_antigravity_gives_its_twenty_three_models():
    models, reason = live_quota.parse_agy_models(agy_text(AGY_MODELS))
    assert reason is None and list(models) == AGY_MODELS and len(models) == 23 and set(models.values()) == {()}
    assert not set(AGY_GONE) & set(models)


@pytest.mark.parametrize("text, reason", [("", "empty"), ("Fetching...\n", "unreadable"), ("two words\tName\n", "unreadable"),
                                          ("good-one\tName\n../up\tName\n", "unreadable"), ("good-one\tName\ngood-tw", "unreadable")])
def test_a_broken_text_of_antigravity_is_not_a_shorter_list(text, reason):
    assert live_quota.parse_agy_models(text) == ({}, reason)


def test_the_model_codex_marks_as_its_own_comes_first():
    assert list(live_quota.parse_codex_models(_list_reply(*CODEX_ROWS))) == ["gpt-7-small", "gpt-7-big", "gpt-6.1-sol"]


def outcome(stdout="", **changes):
    return SimpleNamespace(**{"exit_code": 0, "timed_out": False, "stdout_truncated": False, "stdout_tail": stdout, **changes})


@pytest.mark.parametrize("read, answer", [(live_quota.read_copilot_models, copilot_wire(COPILOT_ROWS).decode()),
                                          (live_quota.read_agy_models, agy_text(AGY_MODELS))])
def test_a_program_that_fails_gives_a_reason_and_never_its_text(monkeypatch, read, answer):
    given = [outcome(answer), outcome(answer, exit_code=1), outcome(answer, timed_out=True), outcome(answer, stdout_truncated=True)]
    monkeypatch.setattr(process, "run", lambda argv, **kwargs: given.pop(0))
    assert [read("app", START)[1] for _ in range(4)] == [None, "failed", "timed_out", "oversized"]

    def broken(argv, **kwargs):
        raise OSError("SECRET")

    monkeypatch.setattr(process, "run", broken)
    assert read("app", START) == ({}, "failed")


# --- what is remembered -----------------------------------------------------------------------------------------------------

def models_of(*names):
    return {name: () for name in names}


def test_the_first_reading_marks_nothing_as_new_and_the_next_one_tells_what_changed(tmp_path):
    store = AppModels(tmp_path)
    store.keep(COPILOT, models_of("a", "b"), now=START, version="1")
    first = store.view(COPILOT, START)
    assert first == {"read_at": START.isoformat(), "models": ["a", "b"], "new": [], "retired": [], "reason": None}
    later = START + timedelta(days=2)
    store.keep(COPILOT, models_of("b", "c"), now=later, version="1")
    assert store.view(COPILOT, later) == {"read_at": later.isoformat(), "models": ["b", "c"], "new": ["c"], "retired": ["a"], "reason": None}
    assert store.listed()[COPILOT] == {"b": (), "c": ()} and store.listed()[COPILOT].retired == ("a",)
    back = later + timedelta(days=1)
    store.keep(COPILOT, models_of("a", "b", "c"), now=back, version="1")
    assert store.view(COPILOT, back)["retired"] == [] and store.view(COPILOT, back)["new"] == ["c"]      # «a» is not new: it came back
    assert store.listed()[COPILOT].retired == ()


def test_new_lasts_a_week_and_the_page_shows_a_retired_model_for_a_month(tmp_path):
    store = AppModels(tmp_path)
    store.keep(COPILOT, models_of("a", "b"), now=START)
    store.keep(COPILOT, models_of("b", "c"), now=START)
    assert store.view(COPILOT, START + timedelta(days=6))["new"] == ["c"] and store.view(COPILOT, START + timedelta(days=8))["new"] == []
    assert store.view(COPILOT, START + timedelta(days=29))["retired"] == ["a"]
    assert store.view(COPILOT, START + timedelta(days=31))["retired"] == []
    assert store.listed()[COPILOT].retired == ("a",)                   # the menu never takes it for a name that a person typed


@pytest.mark.parametrize("reason", ["failed", "empty", "unreadable", "oversized", "timed_out"])
def test_a_reading_that_failed_keeps_the_list_and_its_time(tmp_path, reason):
    store = AppModels(tmp_path)
    store.keep(AGY, models_of("a", "b"), now=START)
    store.failed(AGY, reason, now=START + timedelta(days=1))
    assert store.view(AGY, START + timedelta(days=1)) == {
        "read_at": START.isoformat(), "models": ["a", "b"], "new": [], "retired": [], "reason": reason}
    store.keep(AGY, {}, now=START + timedelta(days=2))                 # an empty list is never kept
    assert store.view(AGY, START)["models"] == ["a", "b"] and store.view(AGY, START)["read_at"] == START.isoformat()


def test_what_was_read_is_there_after_a_restart_and_holds_only_names_and_levels(tmp_path):
    store = AppModels(tmp_path)
    store.keep(COPILOT, live_quota.parse_copilot_models(copilot_wire(COPILOT_ROWS))[0], now=START, version="1.0")
    store.save(COPILOT)
    store.keep(CODEX, {"gpt-7-small": ("low", "high"), "gpt-7-big": ()}, now=START)
    store.save(CODEX)
    saved = (tmp_path / FILE_NAME).read_text(encoding="utf-8")
    assert "SECRET" not in saved and "billing" not in saved and "token" not in saved
    again = AppModels(tmp_path)
    assert again.view(COPILOT, START) == store.view(COPILOT, START) and len(again.view(COPILOT, START)["models"]) == 16
    assert list(again.listed()[CODEX].items()) == [("gpt-7-small", ("low", "high")), ("gpt-7-big", ())]         # in the app's order
    assert again.due(COPILOT, "1.0", START + timedelta(hours=23)) is False and again.due(COPILOT, "1.1", START) is True


@pytest.mark.parametrize("text", [
    "", "{", "[]", '{"schema": "other", "apps": {}}', '{"schema": "maf.app-models/1", "apps": []}',
    '{"schema": "maf.app-models/1", "apps": {"copilot_cli": {"read_at": 7, "models": "x"}, "strange": {}}}',
    json.dumps({"schema": "maf.app-models/1", "apps": {"copilot_cli": {"read_at": START.isoformat(), "models": [
        {"model": "two words", "levels": []}, {"model": "../up"}, "text", {"levels": []}]}}})])
def test_a_broken_or_foreign_file_reads_as_nothing(tmp_path, text):
    (tmp_path / FILE_NAME).write_text(text, encoding="utf-8")
    store = AppModels(tmp_path)
    assert store.listed() == {} and store.view(COPILOT, START)["read_at"] is None and store.due(COPILOT, "1", START) is True


def test_when_a_list_is_read_again(tmp_path):
    store = AppModels(tmp_path)
    assert store.due(AGY, "1", START) is True                          # never read
    store.keep(AGY, models_of("a"), now=START, version="1")
    assert store.due(AGY, "1", START + timedelta(hours=23, minutes=59)) is False
    assert store.due(AGY, "1", START + timedelta(hours=24)) is True
    assert store.due(AGY, "2", START + timedelta(minutes=1)) is True and store.due(AGY, None, START + timedelta(minutes=1)) is False
    failed = START + timedelta(hours=25)
    store.failed(AGY, "failed", now=failed)
    store.save(AGY)
    for same in (store, AppModels(tmp_path)):                          # also after a restart
        assert same.due(AGY, "2", failed + timedelta(minutes=59)) is False
        assert same.due(AGY, "2", failed + timedelta(minutes=60)) is True


def test_nothing_is_written_after_the_server_ended_and_a_withdrawal_leaves_no_file(tmp_path):
    store = AppModels(tmp_path)
    store.keep(AGY, models_of("a"), now=START)
    store.save(AGY)
    store.forget()
    assert not (tmp_path / FILE_NAME).exists() and store.listed() == {}
    store.keep(AGY, models_of("a"), now=START)
    store.close()
    store.save(AGY)
    assert not (tmp_path / FILE_NAME).exists() and list(tmp_path.iterdir()) == []


def test_a_withdrawal_waits_for_who_is_reading_the_file(tmp_path, monkeypatch):
    store = AppModels(tmp_path)
    store.keep(AGY, models_of("a"), now=START)
    store.save(AGY)
    unlink, refused = Path.unlink, [PermissionError("in use"), PermissionError("in use")]

    def busy(path, *args, **kwargs):                                   # on Windows an open file cannot be deleted
        if refused:
            raise refused.pop()
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", busy)
    store.forget()
    assert refused == [] and AppModels(tmp_path).listed() == {} and list(tmp_path.iterdir()) == []


def test_two_programs_that_write_keep_the_app_the_other_one_read(tmp_path):
    page, console = AppModels(tmp_path), AppModels(tmp_path)
    assert page.listed() == console.listed() == {}                     # both looked before anything was there
    page.keep(COPILOT, models_of("a"), now=START)
    page.save(COPILOT)
    console.keep(CODEX, models_of("b"), now=START)
    console.save(CODEX)
    assert set(AppModels(tmp_path).listed()) == {COPILOT, CODEX}


def test_an_app_starts_with_a_model_tried_here_and_never_with_the_first_by_name():
    assert order_models(COPILOT, [*CLAUDE_IN_COPILOT, *USABLE_IN_COPILOT])[0] == "gpt-6-luna"
    assert order_models(COPILOT, [*CLAUDE_IN_COPILOT, "zeta", "alpha"]) == ["zeta", "alpha", *CLAUDE_IN_COPILOT]
    assert order_models(COPILOT, CLAUDE_IN_COPILOT) == []              # they are offered only beside another one to start with
    assert order_models(AGY, AGY_MODELS)[0].startswith("gemini-4-hydrogen-") and AGY_MODELS[0].startswith("claude-")
    assert sorted(order_models(AGY, AGY_MODELS)) == AGY_MODELS
    assert order_models(CODEX, ["gpt-7-small", "gpt-7-big"]) == ["gpt-7-small", "gpt-7-big"]             # Codex says it itself
    assert order_models("claude_cli", ["opus", "sonnet"]) == ["opus", "sonnet"]                          # no reader: as it was


# --- the whole path: from the apps to the menus ---------------------------------------------------------------------------------

class Apps:
    """The installed apps: what each command answers and every command that was run."""

    def __init__(self):
        self.ran, self.hold, self.copilot = [], None, copilot_wire(COPILOT_ROWS).decode()
        self.agy, self.fail, self.codex = agy_text(AGY_MODELS), set(), CODEX_ROWS

    def _seen(self, argv):
        name = argv[0].replace("\\", "/").rsplit("/", 1)[-1]
        self.ran.append((name, *argv[1:]))
        if self.hold is not None:
            assert self.hold.wait(10)
        if name in self.fail:
            raise OSError("SECRET")
        return name

    def run(self, argv, **kwargs):
        name = self._seen(argv)
        if name == "copilot":
            assert '"method":"models.list"' in kwargs["stdin_text"]
        return outcome({"copilot": self.copilot, "agy": self.agy}[name])

    def start(self, argv, **kwargs):
        self._seen(argv)
        return Handle({"id": 1, "result": {}}, _list_reply(*self.codex))

    def names(self):
        return sorted(name for name, *_ in self.ran)


def detector(box):
    def detect(**kwargs):
        return {"contexts": {"packaged_process": {"apps": [
            {"app": app, "detection": "detected" if app not in box.missing else "not_detected", "version": box.version,
             "session": {"state": box.session}} for app in ("claude", "codex", "copilot", "agy")]}}}
    return detect


def plan(box, app):
    if box.session != "signed_in" and app in ("copilot", "antigravity"):     # the quota of these two is what proves their session
        return {"app": app, "status": "not_available", "windows": [], "source": None}
    groups = [("Gemini Models", 20), ("Claude and GPT models", 100)] if app == "antigravity" else [(None, 10)]
    return {"app": app, "status": "ok", "source": {"kind": "copilot_account_quota", "observed_at": START.isoformat()},
            "windows": [{"window": "weekly", "group": group, "used_percent": used, "resets_at": "2027-01-04T00:00:00Z"}
                        for group, used in groups]}


@pytest.fixture
def box(tmp_path, monkeypatch):
    """The program with the four apps on, installed and signed in, and a clock that moves."""
    apps = Apps()
    monkeypatch.setattr(usage_module, "live_quota", live_quota)        # the readers run for real, over the doubles below
    monkeypatch.setattr(usage_module.shutil, "which", lambda name, **_kwargs: str(tmp_path / "bin" / name))
    state = SimpleNamespace(apps=apps, now=START, version="1.2.3", session="signed_in", missing=set(), open=[])

    def start_program():
        world = GuiWorld(tmp_path, monkeypatch)
        world.configure(EXECUTOR_IDS)
        services = world.services
        services.settings.apps_signals_real = True
        services.system.adapters["ollama"] = SimpleNamespace(health=lambda: {"available": False})      # no network in these tests
        services.connections.detector = detector(state)
        services.connections.clock = services.usage.clock = lambda: state.now
        services.usage.plan = lambda app: plan(state, app)
        services.usage.plans = lambda: {"apps": [plan(state, app) for app in ("claude", "codex", "copilot", "antigravity")]}
        state.world, state.services, state.client, state.auth = world, services, world.client, world.auth
        state.open.append(world)
        return state

    state.start_program = start_program
    start_program()
    monkeypatch.setattr(process, "run", apps.run)
    monkeypatch.setattr(process, "start", apps.start)
    yield state
    if apps.hold is not None:
        apps.hold.set()
    for world in state.open:
        settle(world.services.connections)
        world.client.close()
        world.services.runs.close()


def settle(connections):
    deadline = time.monotonic() + 10
    while connections._models_reads or connections._quota_reads:
        assert time.monotonic() < deadline, "a reading never ended"
        time.sleep(0.005)


def open_page(box, **params):
    answer = box.client.get("/gui/api/connections", headers=box.auth, params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()


def read_all(box):
    open_page(box)
    settle(box.services.connections)
    return open_page(box)["app_models"]


def chat(box, executor_id):
    rows = box.client.get("/gui/api/composer/executors", headers=box.auth).json()["executors"]
    return next(row for row in rows if row["executor_id"] == executor_id)


def office(box, executor_id):
    rows = box.client.get("/gui/api/composer/options", headers=box.auth).json()["options"]
    return next(row for row in rows if row["id"] == executor_id)


def test_opening_the_page_reads_each_app_once_with_the_commands_the_permission_names(box):
    first = open_page(box)
    assert first["quota_renewing"] is True                             # the page asks again in a moment, and reads the menus then
    settle(box.services.connections)
    second = open_page(box)
    assert second["quota_renewing"] is False
    assert sorted(box.apps.ran) == [("agy", "models"), ("codex", "app-server"),
                                    ("copilot", "--headless", "--stdio", "--no-auto-update", "--log-level", "error")]
    named = box.client.get("/gui/api/connections/discovery", headers=box.auth).json()["reads"]
    for name, *arguments in box.apps.ran:
        assert arguments in named[name]
    seen = second["app_models"]
    assert set(seen) == set(READERS)
    assert {app: len(row["models"]) for app, row in seen.items()} == {CODEX: 3, COPILOT: 16, AGY: 23}
    assert all(row["read_at"] == START.isoformat() and row["new"] == [] and row["reason"] is None and row["reading"] is False
               for row in seen.values())
    assert open_page(box, cached=1)["app_models"] == seen


def test_a_new_chat_and_an_office_start_with_a_model_that_copilot_has(box):
    assert chat(box, COPILOT)["models"][0] == "gpt-6-luna"             # also before anybody read the list
    read_all(box)
    for row in (chat(box, COPILOT), office(box, COPILOT)):
        assert len(row["models"]) == 16 and row["models"][0] == "gpt-6-luna" and row["available"] is True
        assert row["models"][-5:] == CLAUDE_IN_COPILOT and set(row["models"][:11]) == set(USABLE_IN_COPILOT)
        assert row["model_retired"] == RETIRED_IN_COPILOT and not set(RETIRED_IN_COPILOT) & set(row["models"])
        assert set(row["model_states"].values()) == {"listed"}


def test_antigravity_shows_its_models_and_starts_with_one_tried_here_and_each_keeps_its_quota(box):
    read_all(box)
    row = office(box, AGY)
    assert len(row["models"]) == 23 and row["models"][0].startswith("gemini-4-hydrogen-") and row["model_retired"] == AGY_GONE
    assert row["model_quota"]["gemini-helium-high"]["remaining_percent"] == 80             # USO-T20: also a model of the new list
    assert row["model_quota"]["claude-opus-5-5-high"]["state"] == "spent"
    assert chat(box, AGY)["models"] == row["models"]


def test_after_a_restart_every_list_is_there_and_no_app_is_asked(box):
    read_all(box)
    before = {app: chat(box, app)["models"] for app in (CODEX, COPILOT, AGY)}
    box.apps.ran.clear()
    box.start_program()
    assert {app: chat(box, app)["models"] for app in (CODEX, COPILOT, AGY)} == before
    assert before[CODEX] == ["gpt-7-small", "gpt-7-big", "gpt-6.1-sol"]
    shown = open_page(box, cached=1)["app_models"]                     # nobody measured the apps yet
    assert shown[COPILOT]["read_at"] == START.isoformat() and box.apps.ran == []
    box.now = START + timedelta(hours=2)
    read_all(box)
    assert box.apps.ran == []                                          # two hours later the lists are still good


def test_a_day_later_or_with_another_version_they_are_read_again(box):
    read_all(box)
    box.apps.ran.clear()
    box.now = START + timedelta(hours=23)
    read_all(box)
    assert box.apps.ran == []
    box.now = START + timedelta(hours=24)
    box.apps.agy = agy_text([name for name in AGY_MODELS if not name.startswith("gemini-helium")] + ["gemini-5-first"])
    seen = read_all(box)
    assert box.apps.names() == ["agy", "codex", "copilot"]
    assert seen[AGY]["new"] == ["gemini-5-first"] and seen[AGY]["retired"] == family("gemini-helium", "high", "low", "medium", "xhigh")
    assert office(box, AGY)["model_retired"] == sorted([*AGY_GONE, *family("gemini-helium", "high", "low", "medium", "xhigh")])
    box.apps.ran.clear()
    box.version = "1.3.0"
    for app in (CODEX, COPILOT, AGY):
        box.services.connections.check(app)
    read_all(box)
    assert box.apps.names() == ["agy", "codex", "copilot"]


def test_after_a_failure_it_waits_an_hour_unless_the_person_presses_update(box):
    read_all(box)
    box.apps.ran.clear()
    box.now = failed = START + timedelta(hours=30)
    box.apps.fail = {"agy", "copilot", "codex"}
    seen = read_all(box)
    assert box.apps.names() == ["agy", "codex", "copilot"]
    assert seen[COPILOT]["reason"] == "failed" and seen[COPILOT]["read_at"] == START.isoformat() and seen[COPILOT]["retired"] == []
    assert len(chat(box, COPILOT)["models"]) == 16
    box.apps.ran.clear()
    box.now = failed + timedelta(minutes=59)
    read_all(box)
    assert box.apps.ran == []
    box.apps.fail = set()
    answer = box.client.post(REFRESH, headers=box.auth, json={"app": COPILOT})
    assert answer.status_code == 200 and box.apps.names() == ["copilot"]
    (row,) = answer.json()["apps"].values()
    assert row["read_at"] == box.now.isoformat() and row["reason"] is None and len(row["models"]) == 16
    box.now = failed + timedelta(minutes=61)
    read_all(box)
    assert box.apps.names() == ["agy", "codex", "copilot"]


@pytest.mark.parametrize("answer", ["", "text", copilot_wire([]).decode(), "x" * (live_quota.MODELS_OUTPUT_BYTES + 1)],
                         ids=["nothing", "broken", "empty", "too-large"])
def test_an_answer_that_says_nothing_leaves_the_list_as_it_was(box, answer):
    before = read_all(box)[COPILOT]
    box.apps.copilot, box.now = answer, START + timedelta(days=2)
    after = read_all(box)[COPILOT]
    assert after["reason"] in {"unreadable", "empty", "oversized"}
    assert {**after, "reason": None} == before and office(box, COPILOT)["model_retired"] == RETIRED_IN_COPILOT


def test_each_app_is_read_by_one_reading_at_a_time_and_the_page_does_not_wait(box):
    box.apps.hold = threading.Event()
    begun = time.monotonic()
    assert open_page(box)["quota_renewing"] is True and time.monotonic() - begun < 5
    while len(box.apps.ran) < 3:
        assert time.monotonic() - begun < 10
        time.sleep(0.005)
    seen = open_page(box)
    assert seen["quota_renewing"] is True and all(row["reading"] for row in seen["app_models"].values())
    pressed = threading.Thread(target=lambda: box.client.post(REFRESH, headers=box.auth, json={}))
    pressed.start()
    time.sleep(0.05)
    assert box.apps.names() == ["agy", "codex", "copilot"]
    box.apps.hold.set()
    pressed.join(10)
    assert box.apps.names() == ["agy", "codex", "copilot"]             # the press took the reading that was running


def test_a_console_command_starts_no_reading_that_would_end_with_it(box):
    console = connections_module.ConnectionServices(box.services, detector=detector(box), clock=lambda: box.now)
    answer = console.list()                                            # what «multiagent connections» prints
    settle(console)
    assert box.apps.ran == [] and answer["quota_renewing"] is False and set(answer["app_models"]) == set(READERS)


def no_permission(box):
    box.services.connections.require_discovery_consent = True


def mock_mode(box):
    box.services.settings.apps_signals_real = False


def no_session(box):
    box.session = "signed_out"


def not_installed(box):
    box.missing = {"codex", "copilot", "agy"}


@pytest.mark.parametrize("stop, reason", [(no_permission, "consent_required"), (mock_mode, "mock_mode"), (no_session, "no_session"),
                                          (not_installed, "not_installed")])
def test_nothing_is_run_without_permission_session_or_app_nor_in_mock_mode(box, stop, reason):
    stop(box)
    read_all(box)
    answer = box.client.post(REFRESH, headers=box.auth, json={})
    assert answer.status_code == 200 and {app: row["reason"] for app, row in answer.json()["apps"].items()} == dict.fromkeys(READERS, reason)
    assert box.apps.ran == [] and not (box.services.settings.local_dir / FILE_NAME).exists()


def test_a_program_inside_this_checkout_is_never_run(box, monkeypatch):
    planted = str(STATIC_DIR / "copilot")
    monkeypatch.setattr(usage_module.shutil, "which", lambda name, **_kwargs: planted if name == "copilot" else None)
    assert {app: row["reason"] for app, row in read_all(box).items()} == dict.fromkeys(READERS, "not_found")
    assert box.apps.ran == []


def test_the_file_the_person_chose_for_an_app_is_the_one_that_is_asked(box, monkeypatch, tmp_path):
    chosen = str(tmp_path / "elsewhere" / "agy")
    monkeypatch.setattr(box.services.connections, "chosen_executables", lambda: {AGY: chosen})
    asked = []
    monkeypatch.setattr(live_quota, "read_agy_models", lambda executable, now: (asked.append(executable), ({}, "failed"))[1])
    read_all(box)
    assert asked == [chosen]


def test_withdrawing_the_permission_deletes_what_was_read_and_drops_what_was_being_read(box):
    read_all(box)
    path = box.services.settings.local_dir / FILE_NAME
    assert path.exists()
    box.services.connections.require_discovery_consent = True
    box.apps.hold, box.now = threading.Event(), START + timedelta(days=2)
    box.services.gui_settings.set_app_discovery("accepted", actor="user:gui", channel="gui")
    open_page(box)
    box.client.put("/gui/api/connections/discovery", headers=box.auth, json={"answer": "declined", "measure": False})
    box.apps.hold.set()
    settle(box.services.connections)
    assert not path.exists() and live_app_models(box.services) == {}
    assert all(row["read_at"] is None and row["models"] == [] for row in open_page(box, cached=1)["app_models"].values())


def test_the_route_takes_one_app_or_all_and_nothing_else(box):
    read_all(box)
    box.apps.ran.clear()
    assert box.client.post(REFRESH, json={}).status_code == 401
    assert set(box.client.post(REFRESH, headers=box.auth, json={"app": AGY}).json()["apps"]) == {AGY} and box.apps.names() == ["agy"]
    assert set(box.client.post(REFRESH, headers=box.auth, json={}).json()["apps"]) == set(READERS)
    box.apps.ran.clear()
    for body, status in (({"app": "nothing"}, 404), ({"app": "claude_cli"}, 422), ({"app": 7}, 422), ({"application": AGY}, 422)):
        assert box.client.post(REFRESH, headers=box.auth, json=body).status_code == status, body
    assert box.apps.ran == []


def test_another_app_is_one_more_row_of_the_table(box, monkeypatch):
    monkeypatch.setattr(live_quota, "read_example_models", lambda executable, now: ({"zeta": ("low", "high"), "alpha": ("low",)}, None),
                        raising=False)
    monkeypatch.setitem(app_models.READERS, "claude_cli",
                        Reader("claude_cli", "claude", ("list-models",), "read_example_models", start_with=("alpha",)))
    assert read_all(box)["claude_cli"]["models"] == ["alpha", "zeta"]
    row = office(box, "claude_cli")
    assert row["models"] == ["alpha", "zeta"] and row["model_efforts"] == {"zeta": ["low", "high"], "alpha": ["low"]}
    assert ["list-models"] in box.client.get("/gui/api/connections/discovery", headers=box.auth).json()["reads"]["claude"]


def test_an_app_without_a_reader_is_as_it_was(box):
    before = office(box, "claude_cli")
    read_all(box)
    after = office(box, "claude_cli")
    assert {key: after[key] for key in ("models", "model_efforts", "model_states", "efforts", "model_retired")} == \
        {key: before[key] for key in ("models", "model_efforts", "model_states", "efforts", "model_retired")}
    assert after["model_retired"] == []


# --- the menus, rule by rule ------------------------------------------------------------------------------------------------------

def menu(listed, retired=(), **raw):
    row = {"executor_id": COPILOT, "surface": COPILOT, "available": True, "models": ["gemini-3.8-flash", "gpt-6-luna"],
           "efforts": ["low", "medium", "high"], **raw}
    executors = SimpleNamespace(_composer_options=lambda: {"executors": [row]}, registry=None)
    (shown,) = composer_executor_options(executors, live_models={COPILOT: ModelList(listed, retired)})["executors"]
    return shown


def test_a_retired_model_that_was_used_does_not_come_back_as_a_typed_name():
    shown = menu(models_of("gpt-6-luna"), retired=("kimi-k3",), models=["gpt-6-luna", "kimi-k3", "my-own"],
                 model_states={"kimi-k3": "checked", "my-own": "unverified"})
    assert shown["models"] == ["gpt-6-luna", "my-own"] and shown["model_retired"] == ["kimi-k3"]
    assert "kimi-k3" not in shown["model_states"]


def test_the_levels_that_were_offered_before_are_not_lost():
    shown = menu({"gpt-6-luna": ("low", "high", "xhigh", "max")}, efforts=["low", "high", "xhigh"])        # «xhigh» was read in the help
    assert shown["model_efforts"] == {"gpt-6-luna": ["low", "high", "xhigh"]}


def test_a_claude_model_is_never_the_first_one_of_copilot():
    used = menu({}, models=["claude-opus-5.5", "gemini-3.8-flash", "gpt-6-luna"])                             # a person used it; no list yet
    assert used["models"] == ["gpt-6-luna", "gemini-3.8-flash", "claude-opus-5.5"]
    typed = menu(models_of(*CLAUDE_IN_COPILOT), models=["my-own"])
    assert typed["models"] == ["my-own", *CLAUDE_IN_COPILOT]
    alone = menu(models_of(*CLAUDE_IN_COPILOT, "gpt-6-luna"), models=[], model_refused=["gpt-6-luna"])
    assert alone["models"] == [] and alone["available"] is False                       # nothing to start with: it cannot be chosen


def test_the_effort_of_a_draft_still_reads_model_and_levels(box):
    read_all(box)
    listed = live_app_models(box.services)
    assert listed[CODEX]["gpt-7-big"] and all(isinstance(levels, tuple) for models in listed.values() for levels in models.values())
    assert AppDraftServices(box.services).fit_effort(COPILOT, "gpt-6-luna", "max") == "high"
    assert AppDraftServices(box.services).fit_effort(CODEX, "gpt-7-big", "max") == "max"


def test_composer_options_carries_the_retired_ones_of_a_list_that_was_given(box):
    read_all(box)
    connected = [{"id": COPILOT, "kind": "executor", "enabled": True, "available": True}]
    (row,) = composer_options(box.services, connections=SimpleNamespace(list=lambda: {"connections": connected}))["options"]
    assert row["model_retired"] == RETIRED_IN_COPILOT


# --- decision 1: Claude models inside Copilot, only when the person picks them -----------------------------------------------------

SESSION = "0cb916db-26aa-40f2-86b5-1ba81b225fd2"


def test_the_person_can_launch_a_claude_model_in_copilot(tmp_path, monkeypatch):
    world = GuiWorld(tmp_path, monkeypatch)
    try:
        world.configure({COPILOT})
        response = post_launch(world, launch_body(COPILOT, model="claude-opus-5.5"))
        assert response.status_code == 200, response.text
        argv = world.fake_cli.calls("copilot")[0]["argv"]
        assert argv[argv.index("--model") + 1] == "claude-opus-5.5"
    finally:
        world.client.close()
        world.services.runs.close()


def test_a_job_with_a_claude_model_the_person_chose_goes_on_with_it(tmp_path, monkeypatch):
    world = GuiWorld(tmp_path, monkeypatch)
    try:
        world.configure({COPILOT})
        world.fake_cli.set("copilot", stdout=copilot_out("no envelope here"))
        first = post_launch(world, launch_body(COPILOT, model="claude-opus-5.5")).json()
        world.fake_cli.set("copilot", stdout=copilot_out())
        again = world.services.executors.resume_task(first["task_id"])
        assert again["mode"] == "resume" and again["model"] == "claude-opus-5.5"
        argv = world.fake_cli.calls("copilot")[1]["argv"]
        assert argv[argv.index("--model") + 1] == "claude-opus-5.5" and f"--resume={again['session_id']}" in argv
        world.services.tasks.create_group("ORQ", "Orchestration", actor="user", authorized=True)
        world.services.tasks.create_task("ORQ", "T1", "Task", actor="user", objective="Do it.")
        with pytest.raises(ServiceError) as caught:                    # an agent cannot make that choice
            world.services.executors.run_task("T1", COPILOT, "claude-opus-5.5", actor="agent:worker")
        assert caught.value.details["reason"] == "model_not_supported" and len(world.fake_cli.calls("copilot")) == 2
    finally:
        world.client.close()
        world.services.runs.close()


@pytest.mark.parametrize("resume", [False, True])
def test_a_claude_model_in_copilot_still_gets_no_restricted_data(tmp_path, monkeypatch, resume):
    monkeypatch.setattr(process, "run", lambda *args, **kwargs: pytest.fail("nothing may start"))
    adapter = CopilotAdapter(["copilot"], session_guard=lambda sid: True)
    for described in (privacy("unknown", "unknown"), privacy("provider_hosted", "none"), None):
        request: ExecutorLaunchRequest = copilot_request(tmp_path, model="claude-opus-5.5", data_class="restricted", privacy=described)
        with pytest.raises(CopilotAdapterError) as caught:
            adapter.resume(request, SESSION) if resume else adapter.launch(request)
        assert caught.value.code in {"data_class_not_allowed", "privacy_class_unknown"}
    assert list((tmp_path / "work").iterdir()) == []


def test_the_automatic_choice_still_leaves_claude_out_of_copilot(box):
    adapter = CopilotAdapter(["copilot"])
    assert adapter.refuses_model("claude-opus-5.5") == "claude_model_rejected" and adapter.refuses_model("gpt-6-luna") is None
    descriptor = box.services.executors.registry.get(COPILOT)
    listed = replace(descriptor, model_support=replace(descriptor.model_support, values=frozenset({"claude-opus-5.5", "gpt-6-luna"})))
    models = {name: SimpleNamespace(id=name, model=name) for name in ("claude-opus-5.5", "gpt-6-luna")}
    assert set(model_exclusions(models, listed, adapter)) == {"claude-opus-5.5"}
    read_all(box)                                                      # what the app lists never reaches the catalog declaration
    assert box.services.executors.registry.get(COPILOT).model_support.values == descriptor.model_support.values


# --- the page ---------------------------------------------------------------------------------------------------------------------

def node(body, language="en-US"):
    navigator = f"data:text/javascript,Object.defineProperty(globalThis,'navigator',{{value:{{language:'{language}'}},configurable:true}})"
    result = subprocess.run([NODE, "--import", navigator, "--input-type=module", "-e", body], capture_output=True, text=True,
                            encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_the_page_starts_with_the_first_model_the_server_gives(box):
    read_all(box)
    rows = {app: office(box, app) for app in (COPILOT, AGY)}
    out = node(f"""import {{ appChoice }} from "./js/office-chat-model.js";
const rows = {json.dumps(rows)};
const pick = (id) => appChoice({{ id, models: rows[id].models, needsModel: true, option: rows[id] }});
console.log(JSON.stringify([pick("{COPILOT}").model, pick("{AGY}").model]));""")
    assert out == ["gpt-6-luna", "gemini-4-hydrogen-medium"]


@needs_node
@pytest.mark.parametrize("language, words", [("en-US", "are saved on this computer"), ("es-ES", "se guardan en este equipo")])
def test_the_permission_shows_every_command_the_server_names_and_the_help_says_it(box, language, words):
    discovery = box.client.get("/gui/api/connections/discovery", headers=box.auth).json()
    discovery["reads"]["another"] = [["--list"]]
    out = node(f"""import {{ discoveryView }} from "./extensions/apps/discovery-model.js";
import {{ HELP }} from "./extensions/apps/help.js";
import {{ t }} from "./js/i18n.js";
const given = {json.dumps(discovery)};
const view = (mode) => discoveryView(given, mode);
console.log(JSON.stringify({{ advanced: view("advanced"), simple: view("simple"), help: typeof t("help.apps.discovery") === "object" ? t("help.apps.discovery") : HELP["apps.discovery"] }}));""", language)
    commands = next(line for line in out["advanced"]["lines"] if line["kind"] == "reads")["commands"]
    assert {"agy models", "codex app-server", "copilot --headless --stdio --no-auto-update --log-level error", "another --list"} <= set(commands)
    assert len(commands) == sum(len(steps) for steps in discovery["reads"].values())
    assert words in next(line for line in out["advanced"]["lines"] if line["kind"] == "stored")["text"]
    assert out["simple"]["lines"] == [] and ("models" if language == "en-US" else "modelos") in out["simple"]["scope"]
    assert ("models" if language == "en-US" else "modelos") in out["help"]["more"][1]
