# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""AGE-T01: which ways of use belong to the same app, so a person sees each app once with every way to use it.

The connection rows (``connections.py``) stay one per way: each has its own id, state, button and permission. This table only
says which rows are of the same app, in which order, and which ways have no row. It holds no state, quota or activation,
so it can never disagree with the rows, and it starts and reads nothing.

It is code and not a file of ``catalog/``: it names programs and permissions, and an imported package must not change it.
What a way is for depends on its ``kind`` and never on the app, so a new entry needs no new text.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..executors.contract import Permission
from ..executors.claude import ClaudeAdapter
from ..executors.codex import CodexExecutorAdapter
from ..executors.copilot import CopilotAdapter
from ..executors.antigravity import AntigravityAdapter

# The kinds of way, in the order a person reads them.
TASKS = "tasks"          # give it work: chats, projects and offices
LIVE = "live"            # talk live: only inside an area of an office
OWN_APP = "own_app"      # the person goes on in the app itself, outside the framework
KEY = "key"              # the service of the same provider, with a key: another account, and it may cost money
KINDS = (TASKS, LIVE, OWN_APP, KEY)

# What the framework can do with a way.
CONNECTED = "connected"  # it has a row: ``connection_id`` says where its state, its button and its permission are
NOT_YET = "not_yet"      # the app has it and the framework does not connect to it yet: said in words, never a button
BY_HAND = "by_hand"      # no command is known to open it from here: the person opens it on their computer
STATUSES = (CONNECTED, NOT_YET, BY_HAND)


@dataclass(frozen=True)
class Way:
    kind: str
    connection_id: str | None = None      # the row of ``connections``; only a ``CONNECTED`` way has one
    status: str = CONNECTED


@dataclass(frozen=True)
class Agent:
    """One app. The first way is the recommended one; a way the app does not have is left out."""
    id: str
    name: str
    ways: tuple[Way, ...]


AGENTS: tuple[Agent, ...] = (
    Agent("claude", "Claude", (Way(TASKS, "claude_cli"), Way(OWN_APP, status=BY_HAND))),
    Agent("codex", "Codex", (Way(TASKS, "codex_cli"), Way(LIVE, "codex_acp"), Way(OWN_APP, status=BY_HAND),
                             Way(KEY, "openai"))),
    Agent("copilot", "Copilot", (Way(TASKS, "copilot_cli"), Way(LIVE, status=NOT_YET), Way(OWN_APP, status=BY_HAND))),
    Agent("antigravity", "Antigravity", (Way(TASKS, "antigravity_cli"), Way(LIVE, status=NOT_YET),
                                         Way(OWN_APP, status=BY_HAND), Way(KEY, "gemini"))),
)

# These are the only apps this page can open. Keep the argv on the server: the browser sends only an agent id.
APP_OPEN_COMMANDS: dict[str, tuple[str, ...]] = {
    "claude": ("claude", "--desktop"),
    "codex": ("codex", "app"),
    "copilot": ("copilot", "app"),
}

# Read the adapter declaration, never its explanatory English text. A recipe has no such declaration.
TASK_ADAPTERS = {"claude_cli": ClaudeAdapter, "codex_cli": CodexExecutorAdapter,
                 "copilot_cli": CopilotAdapter, "antigravity_cli": AntigravityAdapter}


def _isolates_personal_connectors(connection_id: str | None) -> bool:
    isolation = getattr(TASK_ADAPTERS.get(connection_id), "isolation", None)
    return isinstance(isolation, dict) and all(isolation.get(permission) for permission in (Permission.READ, Permission.WRITE))


def agents_view() -> list[dict[str, Any]]:
    """The table as the ``agents`` field of the connections answers. A new copy each time."""
    return [{"id": agent.id, "name": agent.name,
             "ways": [{"kind": way.kind, "connection_id": way.connection_id, "recommended": index == 0, "status": way.status,
                       **({"openable": agent.id in APP_OPEN_COMMANDS,
                           "may_open_installer": agent.id == "codex"} if way.kind == OWN_APP else {}),
                       **({"personal_connectors_isolated": _isolates_personal_connectors(way.connection_id)} if way.kind == TASKS else {})}
                      for index, way in enumerate(agent.ways)]}
            for agent in AGENTS]


def only_talks_live(connection_id: str) -> bool:
    """True for the row of a live conversation: active or installed, it still cannot do jobs. An id the table does not know
    (an app the person added) is ``False``: nothing is said about it here."""
    return any(way.kind == LIVE and way.connection_id == connection_id for agent in AGENTS for way in agent.ways)
