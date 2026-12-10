# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T35: «Apps and agents» paints at once and each row says «Checking…» while it is measured.

Doubles stand in for the detector, the quota reader and Ollama: no real program starts and no folder of the person is read.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from test_executor_activations import FakeDetector, never_a_real_cli  # noqa: F401  (the fixture is autouse)

APPS = ("claude_cli", "codex_cli", "copilot_cli", "antigravity_cli")
MODEL = STATIC_DIR / "extensions" / "apps" / "model.js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


class NoOllama:
    """A local Ollama that runs on this machine must not be asked."""

    def health(self):
        return {"available": False}


class CountingDetector(FakeDetector):
    """The shape of ``setup.detect.detect``; it records its keyword arguments and can take its time."""

    def __init__(self, delay=0.0):
        super().__init__()
        self.delay = delay
        self.kwargs: list[dict] = []

    def __call__(self, **kwargs):
        self.kwargs.append(dict(kwargs))
        time.sleep(self.delay)
        return super().__call__(**kwargs)

    @property
    def batches(self):
        return [call for call in self.kwargs if "app" not in call]

    @property
    def singles(self):
        return [call for call in self.kwargs if "app" in call]


def make_env(tmp_path, *, delay=0.0, plans_delay=0.0):
    homes = tmp_path / "homes"
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "token" / "gui-token",
                        gui_claude_home=homes / "claude", gui_codex_home=homes / "codex",
                        gui_copilot_home=homes / "copilot", gui_antigravity_home=homes / "agy")
    services = ApplicationServices.create(settings, dry_run=True)
    services.system.adapters["ollama"] = NoOllama()
    detector = CountingDetector(delay)
    services.connections.detector = detector
    services.executor_activations.detector = detector
    plans = {"calls": 0}

    def counting_plans():
        plans["calls"] += 1
        time.sleep(plans_delay)
        return {"apps": []}

    services.usage.plans = counting_plans
    token = ensure_token(settings.gui_token_file)
    app = create_app(services=services)
    client = TestClient(app, base_url="http://localhost")
    return SimpleNamespace(services=services, detector=detector, plans=plans, client=client,
                           headers={"Authorization": f"Bearer {token}"})


@pytest.fixture
def env(tmp_path):
    world = make_env(tmp_path)
    with world.client:
        yield world
    world.services.runs.close()


def get(env, path):
    return env.client.get("/gui/api" + path, headers=env.headers)


# --- the snapshot -----------------------------------------------------------------------------------------------------------

def test_cached_snapshot_does_not_detect_or_read_quota(tmp_path):
    world = make_env(tmp_path, delay=2.0, plans_delay=1.0)      # a slow detector and slow quota reads must not matter
    try:
        with world.client:
            started = time.perf_counter()
            empty = get(world, "/connections?cached=1")
            first = time.perf_counter() - started
            assert empty.status_code == 200 and first < 0.2
            world.services.connections._last["claude_cli"] = {"id": "claude_cli", "kind": "executor", "installed": True,
                                                              "checked_at": "2026-12-09T20:00:00+00:00"}
            started = time.perf_counter()
            again = get(world, "/connections?cached=1")
            assert time.perf_counter() - started < 0.2
            by_id = {row["id"]: row for row in again.json()["connections"]}
            assert by_id["claude_cli"]["measured"] is True and by_id["claude_cli"]["installed"] is True
            assert by_id["codex_cli"]["measured"] is False
        assert world.detector.kwargs == [] and world.plans["calls"] == 0
    finally:
        world.services.runs.close()


def test_unmeasured_rows_say_so(env):
    rows = get(env, "/connections?cached=1").json()["connections"]
    ids = [row["id"] for row in rows]
    from multiagent.services.connections import IDS
    assert ids == list(IDS)
    assert all(row["measured"] is False for row in rows)
    kinds = {row["id"]: row["kind"] for row in rows}
    assert all(kinds[identifier] == "executor" for identifier in APPS)
    assert kinds["gemini"] == kinds["openai"] == kinds["ollama"] == "model"
    assert all(isinstance(row.get("label"), str) and row["label"] for row in rows)
    assert env.detector.kwargs == [] and env.plans["calls"] == 0


def test_the_plain_route_behaves_as_before(env):
    plain = get(env, "/connections").json()["connections"]
    assert all("measured" not in row for row in plain)
    assert len(env.detector.batches) == 1 and env.detector.singles == []


# --- one measurement at a time ----------------------------------------------------------------------------------------------

def test_list_reads_plans_once(env):
    env.services.connections.list()
    assert env.plans["calls"] == 1
    env.services.connections.list()                  # everything is measured: nothing is read again
    assert env.plans["calls"] == 1


def test_a_single_check_reads_the_plans_and_skips_the_requirements(env):
    env.services.connections.check("codex_cli")
    assert env.plans["calls"] == 1
    assert len(env.detector.singles) == 1 and env.detector.singles[0]["include_requirements"] is False


def test_concurrent_list_calls_detect_once(tmp_path):
    world = make_env(tmp_path, delay=0.5)
    try:
        answers = []
        threads = [threading.Thread(target=lambda: answers.append(world.services.connections.list())) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        assert len(answers) == 2
        assert len(world.detector.batches) == 1 and world.detector.singles == []
        assert world.detector.batches[0]["include_requirements"] is False and world.plans["calls"] == 1
        for answer in answers:
            assert all(row["installed"] is True for row in answer["connections"] if row["id"] in APPS)
    finally:
        world.services.runs.close()


def test_row_checks_of_different_apps_do_not_wait_for_each_other(tmp_path):
    world = make_env(tmp_path, delay=0.5)
    try:
        started = time.perf_counter()
        threads = [threading.Thread(target=world.services.connections.check, args=(identifier,)) for identifier in APPS]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        assert time.perf_counter() - started < 1.6          # four rows of 0.5 s, in parallel (8 s if they queued up)
        assert len(world.detector.singles) == 4
    finally:
        world.services.runs.close()


# --- the activations --------------------------------------------------------------------------------------------------------

def _activate(world, executor_id):
    asked = world.services.executor_activations.request(executor_id)
    world.services.user_approvals.decide(asked["approval_id"], "approve")
    return world.services.executor_activations.activate(executor_id, asked["approval_id"])


def test_activation_status_detects_once(env):
    _activate(env, "claude_cli")
    _activate(env, "codex_cli")
    env.detector.kwargs.clear()
    states = {row["id"]: row["state"] for row in env.services.executor_activations.status()}
    assert states["claude_cli"] == states["codex_cli"] == "active"
    assert len(env.detector.kwargs) == 1
    assert env.detector.kwargs[0]["parallel_apps"] is True and env.detector.kwargs[0]["include_requirements"] is False


def test_activation_drift_still_pauses(env):
    _activate(env, "claude_cli")
    _activate(env, "codex_cli")
    env.detector.set("claude", version="3.0.0")                       # another major version
    env.detector.set("codex", path="D:\\elsewhere\\codex.exe")        # another file
    env.detector.kwargs.clear()
    states = {row["id"]: row for row in env.services.executor_activations.status()}
    assert len(env.detector.kwargs) == 1
    assert states["claude_cli"]["state"] == "paused" and states["codex_cli"]["state"] == "paused"
    assert {change["field"] for change in states["claude_cli"]["changes"]} >= {"major"}
    assert {change["field"] for change in states["codex_cli"]["changes"]} >= {"path"}


def test_a_launch_check_alone_still_detects_by_itself(env):
    _activate(env, "claude_cli")
    env.detector.set("claude", account="someone.else@example.test")
    from multiagent.services import ServiceError
    with pytest.raises(ServiceError) as caught:
        env.services.executor_activations.check_launch("claude_cli")
    assert caught.value.details["reason"] == "executor_paused_changed"


# --- the composer options ---------------------------------------------------------------------------------------------------

def test_composer_options_uses_snapshot(env):
    env.services.connections.list()
    detections, plans = len(env.detector.kwargs), env.plans["calls"]
    answer = get(env, "/composer/options")
    assert answer.status_code == 200 and answer.json()["options"]
    assert len(env.detector.kwargs) == detections and env.plans["calls"] == plans


def test_composer_options_measures_when_a_row_is_missing(env):
    answer = get(env, "/composer/options")
    assert answer.status_code == 200 and answer.json()["options"]
    assert len(env.detector.batches) == 1 and env.plans["calls"] == 1


# --- the page (node) --------------------------------------------------------------------------------------------------------

def _node(script):
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", timeout=60)
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


@needs_node
def test_row_checks_run_in_parallel():
    script = f"""
      import {{ buildAppsView, markRows, rowsToCheck, runRowChecks }} from {json.dumps(MODEL.as_uri())};
      const rows = ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli", "gemini", "ollama"].map((id) => (
        {{ id, kind: id.endsWith("_cli") ? "executor" : "model", measured: false }}));
      rows.push({{ id: "openai", kind: "model", measured: true, checked_at: "2026-12-09T20:00:00+00:00" }});
      const payload = {{ connections: rows }};
      const ids = rowsToCheck(payload, "2026-12-09T21:00:00+00:00");          // openai was measured before the page opened
      const fresh = rowsToCheck(payload, "2026-12-09T19:00:00+00:00");        // measured after: nothing to redo for it
      const shown = buildAppsView(markRows(payload, ids, "checking"), null, "advanced", null);
      const chips = shown.executors.map((item) => item.chip.status);
      let running = 0, peak = 0;
      const events = [];
      const done = await runRowChecks(ids, async (id) => {{
        running += 1; peak = Math.max(peak, running);
        await new Promise((resolve) => setTimeout(resolve, 30));
        running -= 1;
        if (id === "ollama") throw new Error("down");
        return {{ id, measured: true }};
      }}, {{
        limit: 4,
        onDone: (row) => events.push(["done", row.id]),
        onFail: (id) => events.push(["fail", id]),
      }});
      const after = buildAppsView(markRows(payload, ["ollama"], "failed"), null, "advanced", null);
      console.log(JSON.stringify({{ ids, fresh, chips, peak, events, done,
        checking: shown.executors.map((item) => item.checking),
        failed: after.models.map((item) => [item.id, item.checkFailed]) }}));
    """
    out = _node(script)
    assert out["ids"] == ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli", "gemini", "ollama", "openai"]
    assert out["fresh"] == ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli", "gemini", "ollama"]
    assert out["chips"] == ["checking"] * 4 and out["checking"] == [True] * 4
    assert 1 < out["peak"] <= 4
    assert sorted(out["events"]) == sorted([["done", identifier] for identifier in out["ids"] if identifier != "ollama"]
                                           + [["fail", "ollama"]])
    assert out["done"] == {"ok": 6, "failed": 1}
    assert dict(out["failed"])["ollama"] is True and dict(out["failed"])["gemini"] is False


def test_the_page_paints_the_snapshot_and_checks_each_row_by_itself():
    apps = STATIC_DIR / "extensions" / "apps"
    index = (apps / "index.js").read_text(encoding="utf-8")
    assert 'apiGet("/gui/api/connections?cached=1", token)' in index
    assert 'apiGet("/gui/api/connections", token)' not in index          # the slow list is not asked on opening
    assert "Promise.allSettled" not in index.split("async function loadAll")[1].split("useEffect")[0]
    assert "runRowChecks(" in index and "limit: 4" in index
    i18n = (apps / "i18n.js").read_text(encoding="utf-8")
    for key in ("ext.apps.checking", "ext.apps.updating", "ext.apps.check_failed"):
        assert i18n.count(f'"{key}"') == 2                                 # English and Spanish
    assert "Could not check this app. Try again." in i18n and "No se pudo comprobar esta app. Vuelve a intentarlo." in i18n
