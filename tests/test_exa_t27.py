# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T27: Claude takes an effort level, and Codex shows the models and levels it lists itself.

Codex is asked in the same visit that reads its quota (``codex app-server``), so nothing is spent and no other permission is
needed. The list only changes what the menus offer: the checks before a launch are the ones there were. No app is called here."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from multiagent.executors import process
from multiagent.gui import composer_options_api
from multiagent.gui.composer_options_api import composer_executor_options, live_app_models
from multiagent.services import usage as usage_module
from multiagent.sessions import live_quota
from tests.test_gui_executor_launch import EXECUTOR_IDS, GuiWorld, launch_body, post_launch
from tests.test_live_quota import NOW, _codex_reply

LEVELS = ["low", "medium", "high", "xhigh", "max", "ultra"]
LISTED = {"gpt-7-big": tuple(LEVELS), "gpt-7-small": tuple(LEVELS[:5]), "gpt-6.1-sol": tuple(LEVELS)}


def _row(model, levels=LEVELS, **more):
    return {"id": model, "model": model, "displayName": "SECRET", "description": "SECRET", "hidden": False,
            "supportedReasoningEfforts": [{"reasoningEffort": level, "description": "SECRET"} for level in levels], **more}


def _list_reply(*rows):
    return {"id": 3, "result": {"data": list(rows), "nextCursor": None}}


class Handle:
    """The app server: it answers what it was given, in that order, and then has nothing more to say."""

    def __init__(self, *messages):
        self.written, self.cancelled = [], False
        self.lines = [json.dumps(message) for message in messages]

    def write_line(self, line):
        self.written.append(json.loads(line).get("method"))

    def read_line(self, timeout):
        if not self.lines:
            raise TimeoutError("no protocol line received")
        return self.lines.pop(0)

    def cancel(self):
        self.cancelled = True

    def wait(self, timeout):
        return None


def _visit(monkeypatch, *messages):
    handle, kept = Handle({"id": 1, "result": {}}, *messages), []
    monkeypatch.setattr(process, "start", lambda argv, **kwargs: handle)
    observed, note = live_quota.read_codex_live("codex", NOW, on_models=kept.append)
    assert handle.cancelled
    return handle, observed, note, kept


# --- the list Codex gives --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("list_first", [False, True])
def test_one_visit_reads_the_quota_and_the_models_in_any_order(monkeypatch, list_first):
    answers = [_codex_reply(), _list_reply(_row("gpt-7-big"), _row("gpt-7-small", LEVELS[:5]))]
    handle, observed, note, kept = _visit(monkeypatch, *(reversed(answers) if list_first else answers))
    assert handle.written == ["initialize", "initialized", "account/rateLimits/read", "model/list"]
    assert note is None and [window.used_percent for window in observed.windows] == [12, 4]
    assert kept == [{"gpt-7-big": tuple(LEVELS), "gpt-7-small": tuple(LEVELS[:5])}] and "SECRET" not in repr(kept)


def test_a_missing_list_never_costs_the_quota_and_a_missing_quota_never_costs_the_list(monkeypatch):
    _handle, observed, note, kept = _visit(monkeypatch, _codex_reply())
    assert note is None and observed is not None and kept == []
    _handle, observed, note, kept = _visit(monkeypatch, _codex_reply(), {"id": 3, "error": {"message": "SECRET"}})
    assert note is None and observed is not None and kept == []
    _handle, observed, note, kept = _visit(monkeypatch, _list_reply(_row("gpt-7-big")))
    assert observed is None and "SECRET" not in note and list(kept[0]) == ["gpt-7-big"]


def test_unreadable_quota_does_not_shorten_the_model_list_wait(monkeypatch):
    class TimedHandle(Handle):
        def __init__(self):
            super().__init__({"id": 1, "result": {}}, {"id": 2, "error": {"message": "SECRET"}})
            self.timeouts = []

        def read_line(self, timeout):
            self.timeouts.append(timeout)
            return super().read_line(timeout)

    handle = TimedHandle()
    monkeypatch.setattr(process, "start", lambda argv, **kwargs: handle)
    monkeypatch.setattr(live_quota.time, "monotonic", lambda: 100.0)
    observed, note = live_quota.read_codex_live("codex", NOW, on_models=lambda models: None)
    assert observed is None and note and handle.timeouts[-1] > live_quota.CODEX_MODELS_WAIT_SECONDS


def test_live_list_with_only_refused_models_removes_catalog_models(world, monkeypatch):
    raw = {"executor_id": "codex_cli", "surface": "codex_cli", "available": True,
           "models": ["gpt-6.1-sol", "my-own"], "model_states": {"my-own": "unverified"},
           "model_refused": ["gpt-7-big"]}
    declared = {"model_support": {"gpt-6.1-sol"}, "effort_support": {"low"}}
    monkeypatch.setattr(composer_options_api, "_declared", lambda _executors, _id, field: frozenset(declared[field]))
    executors = SimpleNamespace(_composer_options=lambda: {"executors": [raw]}, registry=None)
    (row,) = composer_executor_options(executors, live_models={"codex_cli": {"gpt-7-big": ("low",)}})["executors"]
    assert row["models"] == ["my-own"] and row["model_efforts"] == {}


def test_only_names_with_the_shape_of_a_model_and_of_a_level_are_kept():
    rows = [_row("gpt-7-big"), _row("gpt-7-big", ["low"]), _row("hidden-one", hidden=True), _row("two words"), _row("../up"), _row(7),
            "text", None, _row("odd-levels", ["low", "HIGH level"]), _row("no-levels", []), {"model": "bare"}]
    assert live_quota.parse_codex_models(_list_reply(*rows)) == {
        "gpt-7-big": tuple(LEVELS), "odd-levels": (), "no-levels": (), "bare": ()}
    assert len(live_quota.parse_codex_models(_list_reply(*(_row(f"m-{n}") for n in range(90))))) == live_quota.MAX_CODEX_MODELS
    for strange in (None, [], {"result": []}, {"result": {"data": "x"}}, {"error": {}}):
        assert live_quota.parse_codex_models(strange) == {}


# --- what the menus offer ----------------------------------------------------------------------------------------------

@pytest.fixture
def world(tmp_path, monkeypatch):
    instance = GuiWorld(tmp_path, monkeypatch)
    instance.configure(EXECUTOR_IDS)
    yield instance
    instance.client.close()
    instance.services.runs.close()


def _codex(world, live=None):
    rows = composer_executor_options(world.services.executors, live_models={"codex_cli": live} if live else None)["executors"]
    return next(row for row in rows if row["executor_id"] == "codex_cli")


def test_the_menu_shows_the_models_and_the_levels_of_each_one_as_codex_lists_them(world):
    before = _codex(world)
    row = _codex(world, LISTED)
    assert row["available"] is before["available"] is True and "model_efforts" not in before
    assert row["models"] == list(LISTED) and row["model_states"] == dict.fromkeys(LISTED, "listed")
    accepted = set(before["efforts"])
    assert row["model_efforts"] == {name: [level for level in levels if level in accepted] for name, levels in LISTED.items()}
    assert "unverified" not in row["effort_states"].values()


def test_a_refused_model_or_level_stays_out_and_a_typed_name_stays_in(world, monkeypatch):
    raw = {"executor_id": "codex_cli", "surface": "codex_cli", "available": True, "models": ["gpt-6.1-sol", "my-own", "old-one"],
           "efforts": ["high", "low"], "effort_states": {"high": "checked", "low": "unverified"},
           "effort_refused": {"gpt-7-small": ["max"]}, "model_states": {"gpt-6.1-sol": "checked", "my-own": "unverified", "old-one": "checked"},
           "model_refused": ["gpt-7-big"]}
    declared = {"model_support": {"gpt-6.1-sol", "old-one"}, "effort_support": set(LEVELS[:5])}
    monkeypatch.setattr(composer_options_api, "_declared", lambda _executors, _id, field: frozenset(declared[field]))
    executors = SimpleNamespace(_composer_options=lambda: {"executors": [raw]}, registry=None)
    (row,) = composer_executor_options(executors, live_models={"codex_cli": LISTED})["executors"]
    assert row["models"] == ["gpt-7-small", "gpt-6.1-sol", "my-own"] and row["model_retired"] == ["old-one"]      # MOD-T10
    assert row["model_states"] == {"gpt-7-small": "listed", "gpt-6.1-sol": "listed", "my-own": "unverified"}
    assert row["model_efforts"] == {"gpt-7-small": ["low", "medium", "high", "xhigh"], "gpt-6.1-sol": ["low", "medium", "high", "xhigh", "max"]}
    assert row["effort_states"] == {"high": "checked", "low": "listed", "max": "listed", "medium": "listed", "xhigh": "listed"}
    assert raw["models"] == ["gpt-6.1-sol", "my-own", "old-one"]                          # what the service gave is not touched
    (alone,) = composer_executor_options(executors, live_models={"codex_cli": {"gpt-7-big": ("low",)}})["executors"]
    assert alone["models"] == ["my-own"] and alone["model_efforts"] == {}  # a refused-only list cannot restore the catalog


def test_the_quota_visit_feeds_both_lists_of_the_page(world, monkeypatch, tmp_path):
    usage = world.services.usage
    assert live_app_models(world.services) == {} == live_app_models(SimpleNamespace())
    handle = Handle({"id": 1, "result": {}}, _list_reply(*(_row(name, levels) for name, levels in LISTED.items())), _codex_reply())
    with monkeypatch.context() as patch:
        patch.setattr(usage_module.shutil, "which", lambda name, **_kwargs: str(tmp_path / "bin" / name))
        patch.setattr(usage, "_live_allowed", lambda: True)
        patch.setattr(process, "start", lambda argv, **kwargs: handle)
        usage.codex_runner = usage_module.partial(live_quota.read_codex_live, on_models=usage._keep_codex_models)
        usage._live_plan("codex", NOW)
    assert live_app_models(world.services) == {"codex_cli": LISTED}
    listed = world.client.get("/gui/api/composer/executors", headers=world.auth).json()["executors"]
    assert next(row for row in listed if row["executor_id"] == "codex_cli")["models"] == list(LISTED)
    connected = [{"id": name, "kind": "executor", "enabled": True, "available": True} for name in ("codex_cli", "claude_cli")]
    joined = {row["id"]: row for row in composer_options_api.composer_options(
        world.services, connections=SimpleNamespace(list=lambda: {"connections": connected}))["options"]}
    assert joined["codex_cli"]["models"] == list(LISTED) and joined["codex_cli"]["model_efforts"]["gpt-7-big"]
    assert joined["claude_cli"]["model_efforts"] == {}


def test_a_model_only_codex_lists_can_be_launched_by_the_person(world):
    response = post_launch(world, launch_body("codex_cli", model="gpt-7-big"))
    assert response.status_code == 200, response.text
    argv = world.fake_cli.calls("codex")[0]["argv"]
    assert argv[argv.index("-m") + 1] == "gpt-7-big"


# --- Claude -------------------------------------------------------------------------------------------------------------

def test_a_level_claude_refused_once_does_not_take_the_app_out_of_the_menu():
    row = {"executor_id": "claude_cli", "surface": "claude_cli", "available": False, "models": [], "efforts": ["high", "low"],
           "effort_refused": {"": ["max"]}}
    on = {"available": True}
    assert composer_options_api._executor_available(row, status_row=on) is True
    assert composer_options_api._executor_available({**row, "efforts": []}, status_row=on) is False
    assert composer_options_api._executor_available({**row, "effort_refused": {}, "efforts": []}, status_row=on) is True


@pytest.mark.parametrize("effort, sent", [("max", ["max"]), (None, [])])
def test_the_level_reaches_claude_with_and_without_a_model(world, effort, sent):
    for at, model in enumerate(("opus", None)):
        body = launch_body("claude_cli", model=model)
        body["effort"] = effort
        response = post_launch(world, body)
        assert response.status_code == 200, response.text
        argv = world.fake_cli.calls("claude")[at]["argv"]
        assert [argv[index + 1] for index, word in enumerate(argv) if word == "--effort"] == sent
