# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T31a: a session of the framework gets a short human title; the prompts the framework writes are not titles."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.gui.token import ensure_token
from multiagent.services import session_titles as titles
from multiagent.services.session_titles import is_internal_prompt, short_title, task_title
from launch_click_helpers import post_with_click
from session_fixtures import CLAUDE_ID, CODEX_ID, make_services, make_stores, write_claude, write_codex
from test_orq_t70 import turn_on_claude

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "internal_prompts.json").read_text(encoding="utf-8"))
INTERNAL = "Read maf-prompt-PIL-03-2.md in the current folder and do exactly what it says."


def test_internal_prompts_recognized():
    for text in FIXTURE["internal"]:
        assert is_internal_prompt(text), text


def test_person_text_is_not_internal():
    for text in FIXTURE["person"]:
        assert not is_internal_prompt(text), text
    assert not is_internal_prompt(None)


def test_short_title_cuts_on_word():
    for case in FIXTURE["titles"]:
        assert short_title(case["text"], case["limit"]) == case["expected"], case
    assert len(short_title("word " * 40)) <= 61


def test_task_title_skips_generic():
    assert task_title({"title": "Fix the menu", "objective": "other"}) == "Fix the menu"
    assert task_title({"title": "Single session with executor", "objective": "  hola, revisa el menu\nmore"}) == "hola, revisa el menu"
    assert task_title({"title": "", "objective": "do it"}) == "do it"
    assert task_title({"title": "", "objective": ""}) == ""


@pytest.fixture
def world(tmp_path):
    stores = make_stores(tmp_path)
    services = make_services(stores)
    yield stores, services
    services.runs.close()


def record_session(services, native_id: str, title: str, objective: str, task_id: str) -> None:
    """A task of the framework and the ``executor.session_recorded`` event that names its session."""
    group = "G-" + task_id
    services.tasks.create_group(group, title, actor="user:operator", authorized=True)
    services.tasks.create_task(group, task_id, title, actor="user:operator", objective=objective)
    store = services.tasks.store
    with store.transaction() as conn:
        store.append_event(conn, "executor.session_recorded", actor="user:operator", group_id=group, task_id=task_id,
                           ref=native_id, payload={"executor_id": "claude_cli"})


def listed(services):
    return {s["native_id"]: s for s in services.sessions.list_sessions()["sessions"]}


def test_executor_launch_titles_task_with_person_text(world, monkeypatch):
    stores, services = world
    turn_on_claude(services, stores.tmp / "fake-cli")          # SEC-T09: an app that is off is refused before the click
    monkeypatch.setattr(services.executors, "run_task", lambda *a, **k: {"outcome": "running"})
    client = TestClient(create_app(services=services), base_url="http://localhost")
    token = ensure_token(stores.tmp / "gui-token")
    response = post_with_click(client, services, "/gui/api/executors/launch",          # SEC-T09: after the click
                               headers={"Authorization": f"Bearer {token}"}, json={
        "task": "hola, revisa el menu de la web\nand the footer", "executor_id": "claude_cli", "confirmed": True})
    assert response.status_code in (200, 202), response.text
    task = services.tasks.get_task(response.json()["task_id"])
    assert task["title"] == "hola, revisa el menu de la web"
    assert services.tasks.get_task(task["id"])["objective"].startswith("hola, revisa")
    assert all(g["title"] == "hola, revisa el menu de la web" for g in services.tasks.list_groups())
    client.close()


def test_session_of_framework_task_gets_task_title(world):
    stores, services = world
    write_claude(stores, title=INTERNAL)
    record_session(services, CLAUDE_ID, "Review the menu", "Review the menu of the web", "t-menu")
    found = listed(services)[CLAUDE_ID]
    assert found["title"] == "Review the menu"
    assert found["title_internal"] is False
    assert services.sessions.get_session("claude:" + CLAUDE_ID)["title"] == "Review the menu"


def test_generic_task_title_falls_back_to_the_objective(world):
    stores, services = world
    write_claude(stores, title=INTERNAL)
    record_session(services, CLAUDE_ID, "Single session with executor", "hola, revisa el menu de la web", "t-single")
    assert listed(services)[CLAUDE_ID]["title"] == "hola, revisa el menu de la web"


def test_internal_title_without_task_is_flagged(world):
    stores, services = world
    write_claude(stores, title=INTERNAL)
    write_codex(stores)
    found = listed(services)
    assert found[CLAUDE_ID]["title"] is None and found[CLAUDE_ID]["title_internal"] is True
    assert found[CODEX_ID]["title_internal"] is False


def test_one_query_per_page(world, monkeypatch):
    stores, services = world
    write_claude(stores, title=INTERNAL)
    write_codex(stores)
    calls = []
    original = services.tasks.store.session_task_titles

    def counting(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(services.tasks.store, "session_task_titles", counting)
    assert len(services.sessions.list_sessions()["sessions"]) >= 2
    assert len(calls) == 1
    assert titles.SESSION_EVENT == "executor.session_recorded"
