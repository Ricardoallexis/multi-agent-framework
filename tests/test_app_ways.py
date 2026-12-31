# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""AGE-T01 (part A): which ways of use belong to the same app, and the ``agents`` field of the connections answers.

Doubles stand in for the detector, the quota reader, Ollama and the ACP program: nothing real is started or read.
"""
from __future__ import annotations

import dataclasses
import re

import pytest

from multiagent.gui import STATIC_DIR
from multiagent.services import app_ways
from multiagent.services import executor_activations as ea
from multiagent.services.app_ways import AGENTS, Agent, Way
from multiagent.services.connections import ACP_CONNECTION_ID, APPS, IDS, KEYS
from test_connections import fixture
from test_executor_activations import never_a_real_cli  # noqa: F401  (the fixture is autouse)
from test_gui5_t35 import env, get  # noqa: F401  (a fixture)


def ways_of(agents):
    """``{agent: [(kind, connection_id, status), ...]}`` in the order of the answer."""
    return {agent["id"]: [(way["kind"], way["connection_id"], way["status"]) for way in agent["ways"]] for agent in agents}


# --- the table --------------------------------------------------------------------------------------------------------------

def test_the_ways_each_app_has_today():
    assert ways_of(app_ways.agents_view()) == {
        "claude": [("tasks", "claude_cli", "connected"), ("own_app", None, "by_hand")],
        "codex": [("tasks", "codex_cli", "connected"), ("live", "codex_acp", "connected"),
                  ("own_app", None, "by_hand"), ("key", "openai", "connected")],
        "copilot": [("tasks", "copilot_cli", "connected"), ("live", None, "not_yet"), ("own_app", None, "by_hand")],
        "antigravity": [("tasks", "antigravity_cli", "connected"), ("live", None, "not_yet"),
                        ("own_app", None, "by_hand"), ("key", "gemini", "connected")],
    }
    assert [agent["name"] for agent in app_ways.agents_view()] == ["Claude", "Codex", "Copilot", "Antigravity"]
    assert {agent["id"] for agent in app_ways.agents_view() for way in agent["ways"]
            if way["kind"] == "own_app" and way["openable"]} == {"claude", "codex", "copilot"}


def test_task_ways_report_adapter_isolation_as_a_boolean(monkeypatch):
    from multiagent.executors.claude import ClaudeAdapter

    ways = app_ways.agents_view()
    assert all(agent["ways"][0]["personal_connectors_isolated"] is True for agent in ways)
    assert all("personal_connectors_isolated" not in way for agent in ways for way in agent["ways"][1:])
    monkeypatch.setattr(ClaudeAdapter, "isolation", {})
    assert app_ways.agents_view()[0]["ways"][0]["personal_connectors_isolated"] is False


def test_every_app_row_is_in_the_table_exactly_once():
    used = [way.connection_id for agent in AGENTS for way in agent.ways if way.connection_id is not None]
    assert len(used) == len(set(used))                                  # no row belongs to two apps or two ways
    apps = [way.connection_id for agent in AGENTS for way in agent.ways
            if way.kind in (app_ways.TASKS, app_ways.LIVE) and way.connection_id is not None]
    assert sorted(apps) == sorted([*APPS, ACP_CONNECTION_ID]) == sorted(ea.EXECUTOR_IDS)      # a new app cannot stay without a box
    keys = [way.connection_id for agent in AGENTS for way in agent.ways if way.kind == app_ways.KEY]
    assert set(keys) <= set(KEYS)                                       # a key is always the row of a service that takes one


def test_the_table_is_well_formed():
    assert len({agent.id for agent in AGENTS}) == len(AGENTS)
    for agent in AGENTS:
        kinds = [way.kind for way in agent.ways]
        assert kinds and len(kinds) == len(set(kinds)) and set(kinds) <= set(app_ways.KINDS)
        assert [app_ways.KINDS.index(kind) for kind in kinds] == sorted(app_ways.KINDS.index(kind) for kind in kinds)
        for way in agent.ways:
            assert way.status in app_ways.STATUSES
            # only a way the program is connected to has a row, and with it a state and a button
            assert (way.connection_id is not None) == (way.status == app_ways.CONNECTED)
    with pytest.raises(dataclasses.FrozenInstanceError):
        AGENTS[0].name = "Other"


def test_the_first_way_is_the_recommended_one():
    for agent in app_ways.agents_view():
        assert [way["recommended"] for way in agent["ways"]] == [True] + [False] * (len(agent["ways"]) - 1)
        assert agent["ways"][0]["kind"] == app_ways.TASKS


def test_the_page_calls_each_app_the_same():
    source = (STATIC_DIR / "js" / "app-names.js").read_text(encoding="utf-8")
    names = dict(re.findall(r'^  (\w+): "([^"]+)",$', source, re.MULTILINE))
    assert "claude" in names
    known = [agent for agent in AGENTS if agent.id in names]
    assert [agent.name for agent in known] == [names[agent.id] for agent in known]


def test_a_live_way_is_told_apart_from_one_that_does_jobs():
    assert [identifier for identifier in IDS if app_ways.only_talks_live(identifier)] == ["codex_acp"]
    assert app_ways.only_talks_live("recipe_example") is False          # an app the person added is not in the table
    assert app_ways.only_talks_live("") is False


# --- the answers ------------------------------------------------------------------------------------------------------------

def test_list_and_snapshot_carry_the_agents_and_leave_the_rows_alone():
    service = fixture(acp_installed=True)
    before = service.snapshot()
    listed = service.list()
    after = service.snapshot()
    assert before["agents"] == listed["agents"] == after["agents"] == app_ways.agents_view()
    for answer in (before, listed, after):
        ids = [row["id"] for row in answer["connections"]]
        assert ids == list(IDS)
        assert {way["connection_id"] for agent in answer["agents"] for way in agent["ways"]} - {None} <= set(ids)
        assert not any("agents" in row or "ways" in row for row in answer["connections"])
    # the state, the quota and the activation stay in their row: the two can never disagree
    for agent in listed["agents"]:
        assert set(agent) == {"id", "name", "ways"}
        assert all(set(way) == ({"kind", "connection_id", "recommended", "status", "personal_connectors_isolated"}
                                if way["kind"] == "tasks" else {"kind", "connection_id", "recommended", "status", "openable", "may_open_installer"}
                                if way["kind"] == "own_app" else {"kind", "connection_id", "recommended", "status"})
                   for way in agent["ways"])


def test_an_entry_added_to_the_table_comes_out_in_every_answer(monkeypatch):
    service = fixture()
    monkeypatch.setattr(app_ways, "AGENTS", (*AGENTS, Agent("example", "Example", (Way(app_ways.TASKS, "example_cli"),))))
    expected = {"id": "example", "name": "Example",
                "ways": [{"kind": "tasks", "connection_id": "example_cli", "recommended": True, "status": "connected",
                          "personal_connectors_isolated": False}]}
    for answer in (service.snapshot(), service.list()):
        assert answer["agents"][-1] == expected and len(answer["agents"]) == len(AGENTS) + 1
        assert [row["id"] for row in answer["connections"]] == list(IDS)            # no row is made up for it


def test_a_caller_that_changes_the_answer_does_not_change_the_table():
    service = fixture()
    answer = service.snapshot()
    answer["agents"][0]["ways"][0]["connection_id"] = "changed"
    answer["agents"].clear()
    assert service.snapshot()["agents"] == app_ways.agents_view()
    assert app_ways.agents_view()[0]["ways"][0]["connection_id"] == "claude_cli"


def test_the_routes_of_the_page_carry_the_agents(env):  # noqa: F811
    cached = get(env, "/connections?cached=1").json()
    assert ways_of(cached["agents"]) == ways_of(app_ways.agents_view())
    assert env.detector.kwargs == [] and env.plans["calls"] == 0        # known at once: nothing is searched for it
    assert get(env, "/connections").json()["agents"] == cached["agents"]
    checked = env.client.post("/gui/api/connections/codex_cli/check", headers=env.headers, json={}).json()
    assert checked["id"] == "codex_cli" and "agents" not in checked     # one row is still only that row


def test_each_way_keeps_its_own_activation(env):  # noqa: F811
    """Codex is one app with two permissions: turning one way on or off never moves the other."""
    connections, activations = env.services.connections, env.services.executor_activations
    connections._acp_resolver = lambda cwd: "synthetic-acp"
    connections._acp_probe_result = {"status": "compatible", "protocol_version": 1}
    connections._acp_probe_path = "synthetic-acp"

    def turn_on(executor_id):
        asked = activations.request(executor_id)
        env.services.user_approvals.decide(asked["approval_id"], "approve")      # the double of the person
        assert activations.activate(executor_id, asked["approval_id"])["state"] == "active"

    codex = next(agent for agent in connections.snapshot()["agents"] if agent["id"] == "codex")
    tasks, live = (way["connection_id"] for way in codex["ways"][:2])
    turn_on(live)
    assert activations.active_ids() == [live]
    turn_on(tasks)
    assert activations.active_ids() == [tasks, live]
    saved = activations._read()[live]
    activations.deactivate(tasks)
    assert activations.active_ids() == [live] and activations._read() == {live: saved}
    turn_on(tasks)
    saved = activations._read()[tasks]
    activations.deactivate(live)
    assert activations.active_ids() == [tasks] and activations._read() == {tasks: saved}
    assert next(agent for agent in connections.snapshot()["agents"] if agent["id"] == "codex") == codex
