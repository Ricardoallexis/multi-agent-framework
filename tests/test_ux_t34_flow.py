# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T34, whole: a person writes to an app, stops it with the round button, writes again in the same box and starts a clean
chat. The real page in Edge, the real GUI server and a fake app; no real app is started and no quota is spent."""
from __future__ import annotations

import pytest

from test_orq_t71b import world  # noqa: F401  (the fixtures are used by name)
from test_orq_t73a_backend import agy, result  # noqa: F401
from tests.test_chat_switch_flow import edge, envelope, person, prompts, pytestmark  # noqa: F401
from tests.test_gui5_t68 import live  # noqa: F401

ASK = "Write a price list for a bakery"
NEXT = "Only the bread, please"


def test_stop_write_again_and_start_a_clean_chat(agy, live, person, tmp_path):  # noqa: F811
    server = live()
    server.hold(tmp_path / "hold")                        # the app works until the person stops it
    page = person(server, "es")
    page.press(".side-item")
    page.get("location.hash = '#new'")
    page.press("#ns-executor-trigger")
    page.press('[data-executor="antigravity_cli"]')
    page.press('input[data-kind="model"][data-value="gemini-4-hydrogen"]')
    page.press("#ns-executor-trigger")
    page.until("!person.shown(document.querySelector('#ns-executor-popover'))")
    page.write("#ns-composer-input", ASK)
    page.enter()

    page.until("person.shown(document.querySelector('.ns-stop-round > .ns-send'))")
    first = page.get("location.hash").rsplit("/", 1)[1]
    assert page.get("document.querySelector('#ns-composer-input').disabled") is True
    assert page.get("person.shown(document.querySelector('.ns-plus'))") is False      # nothing of its own to offer while the app works
    page.press(".ns-stop-round > .ns-send")
    page.until("person.shown(document.querySelector('.ns-stop-confirm'))")
    assert page.get("""(() => { const at = (name) => document.querySelector(name).getBoundingClientRect();
        return at('.ns-stop-confirm').bottom <= at('.ns-stop-round > .ns-send').top; })()""") is True
    page.press(".ns-stop-confirm .btn")

    # Stopped: no failure is told, and the box takes the next message.
    page.until("!document.querySelector('.ns-stop-round') && !document.querySelector('#ns-composer-input').disabled")
    page.until("/Detenida/.test(person.text('.ns-track') || '')")
    assert "fall" not in page.get("document.querySelector('.ns-thread').innerText").lower()
    assert agy.services.tasks.get_task(first)["state"] == "paused"
    (tmp_path / "hold").unlink()
    page.write("#ns-composer-input", NEXT)
    page.press(".ns-send-slot .ns-send")
    second = page.until(f"location.hash.startsWith('#new/exec/') && !location.hash.endsWith({first!r}) && location.hash").rsplit("/", 1)[1]
    page.until("person.shown(document.querySelector('.ns-executor-response'))")
    assert page.get("person.said()")[-1].startswith(NEXT)
    assert agy.services.tasks.get_task(second)["state"] == "submitted" and len(prompts(agy, "antigravity_cli")) == 2      # the same app
    told = envelope(prompts(agy, "antigravity_cli")[-1])
    assert NEXT in told["objective"] and ASK in str(told["previous_chat"])      # the app gets what was asked before

    # What was written and not sent goes along to the clean chat, and nothing else does.
    page.write("#ns-composer-input", "/")
    page.until("person.shown(document.querySelector('.ns-slash'))")
    page.write("#ns-composer-input", "Another idea")
    page.press(".ns-fresh-chat")
    page.until("location.hash === '#new' && document.querySelector('#ns-composer-input')?.value === 'Another idea'")
    assert page.get("person.said()") == []
    assert page.problems() == []
