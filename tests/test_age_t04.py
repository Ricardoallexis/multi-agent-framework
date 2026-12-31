"""AGE-T04: opening a person's app from its box never sends a job or a browser command."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from multiagent.document_trust import DetectionPolicy
from multiagent.gui import open_in_app
from multiagent.services import app_ways
from test_gui_open_in_app import world  # noqa: F401 - fixture
from test_gui_agent_box import needs_node, page


@pytest.fixture
def app_launcher(monkeypatch):
    calls = []
    paths = {name: f"C:/fixed-bin/{name}.cmd" for name in ("claude", "codex", "copilot")}
    monkeypatch.setattr(open_in_app, "launch_supported", lambda: True)
    monkeypatch.setattr(open_in_app.shutil, "which", lambda name, **kwargs: paths.get(name))
    monkeypatch.setattr(open_in_app, "_last_launch", None)
    monkeypatch.setattr(open_in_app.subprocess, "Popen",
                        lambda args, **kwargs: calls.append(SimpleNamespace(args=args, kwargs=kwargs)))
    return calls


def post_app(world, agent_id, **kwargs):
    return world.client.post(f"/gui/api/apps/{agent_id}/open", headers=world.auth, json=kwargs)


@pytest.mark.parametrize("agent_id,command", [
    ("claude", ["claude", "--desktop"]),
    ("codex", ["codex", "app"]),
    ("copilot", ["copilot", "app"]),
])
def test_only_fixed_commands_are_launched(world, app_launcher, agent_id, command):
    response = post_app(world, agent_id, command=["evil", "--run"], folder="C:/private")
    assert response.status_code == 200
    assert response.json() == {"launched": True, "agent_id": agent_id}
    assert "command" not in response.text and "fixed-bin" not in response.text
    (call,) = app_launcher
    assert call.args == [f"C:/fixed-bin/{agent_id}.cmd", *command[1:]]
    assert call.kwargs["shell"] is False
    assert call.kwargs["creationflags"] == open_in_app.CREATE_NEW_CONSOLE
    assert call.kwargs["cwd"] == open_in_app.working_folder()[0]
    assert call.kwargs["env"]["NoDefaultCurrentDirectoryInExePath"] == "1"
    events = [e for e in world.services.tasks.events() if e["type"] == "app.opened"]
    assert len(events) == 1 and events[0]["actor"] == "user:gui" and events[0]["ref"] == agent_id
    assert events[0]["payload"] == {}


def test_unknown_apps_have_no_command_or_button(world, app_launcher):
    for agent_id in ("antigravity", "unknown"):
        response = post_app(world, agent_id)
        assert response.status_code == 404
    assert app_launcher == []
    own = {agent["id"]: next(way for way in agent["ways"] if way["kind"] == "own_app")
           for agent in app_ways.agents_view()}
    assert {name for name, way in own.items() if way["openable"]} == {"claude", "codex", "copilot"}
    assert own["codex"]["may_open_installer"] is True
    assert all("command" not in way for way in own.values())


def test_second_click_waits_and_does_not_launch(world, app_launcher):
    assert post_app(world, "claude").status_code == 200
    response = post_app(world, "copilot")
    assert (response.status_code, response.json()["detail"]["code"]) == (429, "too_many_launches")
    assert len(app_launcher) == 1


def test_document_policy_requires_this_apps_click(world, app_launcher, monkeypatch):
    world.services.system.engine.document_policy = DetectionPolicy.PAUSE
    assert post_app(world, "codex").status_code == 200
    assert len(app_launcher) == 1
    open_in_app._last_launch = None
    monkeypatch.setattr(open_in_app, "confirmed_app_open_approval", lambda agent_id: ())
    response = post_app(world, "claude")
    assert (response.status_code, response.json()["detail"]["code"]) == (403, "effect_not_authorized")
    assert len(app_launcher) == 1


def test_launch_disabled_stays_disabled(world, app_launcher):
    world.services.system.settings.gui_allow_launch = False
    response = post_app(world, "claude")
    assert (response.status_code, response.json()["detail"]["code"]) == (403, "launch_disabled")
    assert app_launcher == []


@needs_node
def test_box_sends_only_the_id_even_when_jobs_are_paused():
    out = page(r"""
      const data = everything();
      data.states.codex_cli = "paused";
      await load(data);
      const own = line("Codex", "own_app");
      const before = words(own);
      server["/gui/api/apps/codex/open"] = { launched: true, agent_id: "codex" };
      button(own, "Open app").emit("click"); await settle();
      const after = words(line("Codex", "own_app"));
      console.log(JSON.stringify({ before, after, calls: calls.filter((call) => call.includes("/apps/")),
        antigravity: labels(line("Antigravity", "own_app")) }));
    """)
    assert "If you do not have it installed, its installer may open." in out["before"]
    assert out["calls"] == ["POST /gui/api/apps/codex/open"]
    assert "It is opening on your computer." in out["after"]
    assert out["antigravity"] == []


@needs_node
def test_a_second_click_too_soon_says_it_in_plain_words():
    out = page(r"""
      await load(everything());
      const usual = globalThis.fetch;
      globalThis.fetch = (path, options) => String(path).endsWith("/apps/claude/open") ? Promise.resolve({ ok: false, status: 429,
        json: async () => ({ detail: { code: "too_many_launches", message: "Another launch just happened" } }) }) : usual(path, options);
      button(line("Claude", "own_app"), "Open app").emit("click"); await settle();
      const after = words(line("Claude", "own_app"));
      globalThis.fetch = (path, options) => String(path).endsWith("/apps/claude/open") ? Promise.resolve({ ok: false, status: 500,
        json: async () => ({ detail: { code: "strange_code", message: "odd" } }) }) : usual(path, options);
      button(line("Claude", "own_app"), "Open app").emit("click"); await settle();
      console.log(JSON.stringify({ after, odd: words(line("Claude", "own_app")), codex: words(line("Codex", "own_app")) }));
    """)
    assert "Another app was just opened. Wait a moment and try again." in out["after"]
    assert "The app could not be opened. Try again." in out["odd"] and "strange_code" not in out["odd"]
    assert "too_many_launches" not in out["after"] and "just opened" not in out["codex"]


@needs_node
def test_there_is_no_button_until_the_program_says_that_it_can_open_apps():
    out = page(r"""
      const own = () => ({ buttons: labels(line("Claude", "own_app")), state: state("Claude", "own_app") });
      const seen = {};
      for (const [name, setup] of Object.entries({ linux: { allow_launch: true, console_supported: false },
        off: { allow_launch: false, console_supported: true }, ready: { allow_launch: true, console_supported: true } })) {
        hold.add("setup"); await load(everything()); seen[name + "Before"] = own();
        server.setup = { ...server.setup, ...setup }; const request = await take("setup"); hold.delete("setup");
        request.answer(server.setup); await settle(); seen[name] = own();
      }
      console.log(JSON.stringify(seen));
    """)
    by_hand = {"buttons": [], "state": "Open it yourself on your computer"}
    assert out == {"linuxBefore": by_hand, "linux": by_hand, "offBefore": by_hand, "off": by_hand, "readyBefore": by_hand,
                   "ready": {"buttons": ["Open app"], "state": None}}
