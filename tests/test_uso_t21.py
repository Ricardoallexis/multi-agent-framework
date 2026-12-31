# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""USO-T21: lifting a saved usage-limit pause of an app from Apps and models.

The backend tests exercise the real ``create_app`` GUI router, task/event store and ``ExecutorServices.lift_pause`` with
synthetic fixtures and a fake executor (never touching real CLIs). The GUI tests run the real extension modules in Node."""
from __future__ import annotations

import json
import re
import sys
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import pytest
from fastapi.testclient import TestClient

from edge_gate import needs_edge
from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.executors.contract import (
    CommandRecord, ExecutorRunResult, FailureKind, OpenTarget, RunStatus,
)
from multiagent.executors.registry import ExecutorRegistry
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from multiagent.services.assignment import AssignmentServices
from multiagent.services.connections import APPS as APP_IDS, ConnectionServices
from multiagent.tasks.envelopes import TASK_RESULT_SCHEMA
from tests.test_gui_agent_box import EDGE_PAGE, EDGE_RUN, needs_node, page, run_edge
from tests.test_ux_t23 import run_node

APPS = STATIC_DIR / "extensions" / "apps"
NOW = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
LATER = "2026-12-31T18:30:00Z"
EXPECTED_UNTIL = "2026-12-31T18:32:00+00:00"  # RESUME_MARGIN (+2 min) formatted as UTC ISO by services/executors.py
RESULT = {"schema": TASK_RESULT_SCHEMA, "base_commit": "", "patch": None, "summary": "Done.",
          "decisions": [], "contract_changes": "", "tests_not_run": [], "requests": []}
EVIDENCE = {"source": "test", "provenance": "operator_test", "scope": "codex_cli", "observed_at": "2026-12-31"}
FORBIDDEN_SIMPLE = re.compile(r"\b(?:CLI|ACP|MCP|API|JSON|MOCK|agy|prompt|workflow)\b", re.I)


@dataclass(frozen=True)
class _FakeResult(ExecutorRunResult):
    effective: Mapping[str, Any] | None = None


class _FakeCodex:
    adapter_id = "codex_cli"
    version = "1"

    def __init__(self, executor_id: str = "codex_cli"):
        self.executor_id = executor_id
        self.script: list[dict[str, Any]] = []
        self.runs = 0

    def describe(self, config):
        from multiagent.routing.executor_capabilities import descriptor_from_declaration, validate_executor_descriptor
        base = descriptor_from_declaration(self.executor_id, {"surface": self.executor_id, **dict(config or {})})
        return validate_executor_descriptor(replace(base, mode="automatic", adapter_id=self.adapter_id,
                                                    adapter_version=self.version))

    def build_command(self, request):
        return [sys.executable, "-c", "pass"]

    def build_resume_command(self, request, session_id):
        return [sys.executable, "-c", "pass"]

    def render_prompt(self, request):
        return "prompt"

    def parse_output(self, stdout):
        return None, None, None

    def classify_failure(self, exit_code, stderr):
        return FailureKind.PLAN_LIMIT

    def open_target(self, session_id):
        return OpenTarget("url", f"fake://{session_id}")

    def launch(self, request):
        return self._run(None, request)

    def resume(self, request, session_id):
        return self._run(session_id, request)

    def _run(self, resume_session, request):
        self.runs += 1
        step = self.script.pop(0) if self.script else {}
        sid = resume_session or str(uuid.uuid4())
        command = CommandRecord(argv=("fake",), cwd=str(request.workdir), started_at=NOW.isoformat(),
                                exit_code=1 if step.get("limit") else 0)
        if step.get("limit") is not None:
            return _FakeResult(status=RunStatus.QUOTA_EXHAUSTED, session_id=sid, result_envelope=None, usage=None,
                               command=command, stderr_tail="limit reached", limit=step["limit"])
        return _FakeResult(status=RunStatus.COMPLETED, session_id=sid, result_envelope=dict(RESULT),
                           usage={"output_tokens": 1}, command=command)


def _world(tmp_path: Path, *, executor_id: str = "codex_cli", used_percent: float = 10.0) -> SimpleNamespace:
    local_dir = tmp_path / "local"
    workdir = tmp_path / "work"
    workdir.mkdir(parents=True, exist_ok=True)
    settings = Settings(_env_file=None, local_dir=local_dir, worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=local_dir / "gui-token")
    services = ApplicationServices.create(settings)
    fake = _FakeCodex(executor_id)
    decl = {"surface": executor_id, "adapter_id": fake.adapter_id, "enabled": True, "mode": "automatic",
            "model_support": {"status": "supported", "values": ["gpt-test"], **EVIDENCE},
            "effort_support": {"status": "supported", "values": ["high"], **EVIDENCE},
            "resume": {"status": "supported", "values": ["--resume <id>"], **EVIDENCE}}
    config = {"version": 1, "requirement_map": {}, "data_classifications": {}, "profiles": {},
              "executors": {executor_id: decl},
              "task_workdirs": {"HOLD1": str(workdir), "HOLD2": str(workdir)},
              "operator_boundary": {"operator_id": "ops", "authorized_aliases": ["agent:verified"],
                                    "claim_actor_alias": "agent:verified", "operator_grants": [],
                                    "alias_grants": {"agent:verified": []}}}
    services.system.catalog.executor_routing = config
    services.system.catalog.executor_routing_valid = True
    services.assignment = AssignmentServices(services, registry=ExecutorRegistry(config, [fake]))
    services.executors.clock = lambda: NOW
    services.tasks.create_group("GRP", "Work", actor="user", authorized=True)
    services.tasks.create_task("GRP", "HOLD1", "Task one", actor="user", objective="Do task one.")
    services.tasks.create_task("GRP", "HOLD2", "Task two", actor="user", objective="Do task two.")

    quota_state = {"used": used_percent}

    def detector(**kwargs):
        return {"contexts": {"packaged_process": {"apps": [
            {"app": app, "detection": "detected", "version": "1.2.3", "session": {"state": "signed_in"}}
            for app in ("claude", "codex", "copilot", "agy")]}}}

    services.usage = SimpleNamespace(plans=lambda: {"apps": [
        {"app": app, "status": "ok", "windows": [
            {"window": "weekly", "used_percent": quota_state["used"], "resets_at": LATER}]}
        for app in ("claude", "codex", "copilot", "antigravity")]})
    services.connections = ConnectionServices(services, detector=detector, clock=lambda: NOW,
                                              require_discovery_consent=False)
    token = ensure_token(settings.gui_token_file)
    return SimpleNamespace(services=services, fake=fake, quota=quota_state, token=token,
                           auth={"Authorization": f"Bearer {token}"})


def _pause_with_limit(world: SimpleNamespace, *, kind: str = "plan_limit", reset_at: str | None = LATER,
                      task_id: str = "HOLD1") -> None:
    world.fake.script.append({"limit": {
        "kind": kind, "window": "weekly", "reset_at": reset_at,
        "reset_source": "app_epoch" if reset_at else "none",
        "reset_confidence": "high" if reset_at else "none",
        "reset_zone": "UTC" if reset_at else None, "evidence": "limit hit",
    }})
    world.services.executors.run_task(task_id, "codex_cli")


# --- 1. Route, authority and backend pause behaviour ----------------------------------------------------------------


def test_only_the_gui_person_can_lift_pause_and_only_for_the_four_apps(tmp_path):
    world = _world(tmp_path)
    _pause_with_limit(world)
    with TestClient(create_app(services=world.services), base_url="http://localhost") as client:
        # Unauthenticated calls and wrong HTTP methods are rejected; nothing is lifted.
        assert client.post("/gui/api/connections/codex_cli/lift-pause", json={}).status_code == 401
        assert client.get("/gui/api/connections/codex_cli/lift-pause", headers=world.auth).status_code == 405
        # No /api/v1/connections/.../lift-pause route exists.
        assert client.post("/api/v1/connections/codex_cli/lift-pause", json={}).status_code in (404, 405)
        # Only the four apps are accepted.
        for bad_id in ("codex_acp", "gemini", "openai", "ollama", "my-agent", "unknown", "bad id!"):
            resp = client.post(f"/gui/api/connections/{bad_id}/lift-pause", headers=world.auth, json={})
            assert resp.status_code in (404, 422), bad_id
        # Client cannot supply actor or unknown fields.
        for bad_body in ({"actor": "system:agent"}, {"extra": True}, {"reason": 123}):
            resp = client.post("/gui/api/connections/codex_cli/lift-pause", headers=world.auth, json=bad_body)
            assert resp.status_code == 422, bad_body
        lifted_events = [e for e in world.services.tasks.events() if e["type"] == "executor.pause_lifted"]
        assert lifted_events == []
    world.services.runs.close()


def test_lifting_a_saved_pause_records_user_gui_returns_held_count_and_fresh_connection(tmp_path):
    world = _world(tmp_path)
    _pause_with_limit(world, kind="plan_limit", reset_at=LATER, task_id="HOLD1")
    with TestClient(create_app(services=world.services), base_url="http://localhost") as client:
        listed = client.get("/gui/api/connections", headers=world.auth).json()
        codex_before = next(row for row in listed["connections"] if row["id"] == "codex_cli")
        assert codex_before["reason"] == "quota_paused" and codex_before["pause"] == {"until": EXPECTED_UNTIL}

        resp = client.post("/gui/api/connections/codex_cli/lift-pause", headers=world.auth, json={})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["lifted"] is True
        assert data["held_tasks"] == 1 and isinstance(data["held_tasks"], int)
        assert "HOLD1" not in resp.text and "HOLD2" not in resp.text
        assert data["connection"]["id"] == "codex_cli"
        assert "pause" not in data["connection"] and data["connection"]["available"] is True

        # The held task is ready for resume_due, not resumed automatically by lift_pause.
        assert world.services.tasks.get_task("HOLD1")["state"] == "paused"
        due = world.services.executors.resume_due(dry_run=True)
        assert [item["task_id"] for item in due["due"]] == ["HOLD1"] and due["due"][0]["why"] == "lifted"
        lifted_events = [e for e in world.services.tasks.events() if e["type"] == "executor.pause_lifted"]
        assert len(lifted_events) == 1 and lifted_events[0]["actor"] == "user:gui"

        # Open-ended pause (until=None) also reports until=None and lifts cleanly.
        _pause_with_limit(world, kind="credits_exhausted", reset_at=None, task_id="HOLD2")
        before_open = client.post("/gui/api/connections/codex_cli/check?retry=1", headers=world.auth, json={}).json()
        assert before_open["pause"] == {"until": None}
        open_resp = client.post("/gui/api/connections/codex_cli/lift-pause", headers=world.auth, json={})
        assert open_resp.status_code == 200
        open_data = open_resp.json()
        assert (open_data["lifted"], open_data["was_open_ended"], open_data["was_until"]) == (True, True, None)
        assert open_data["held_tasks"] == 2
        assert "pause" not in open_data["connection"]
    world.services.runs.close()


def test_without_a_saved_pause_lift_pause_writes_nothing(tmp_path):
    world = _world(tmp_path, used_percent=100.0)
    with TestClient(create_app(services=world.services), base_url="http://localhost") as client:
        before_row = client.post("/gui/api/connections/codex_cli/check", headers=world.auth, json={}).json()
        assert before_row["reason"] == "quota_paused" and "pause" not in before_row
        before_events = list(world.services.tasks.events())
        resp = client.post("/gui/api/connections/codex_cli/lift-pause", headers=world.auth, json={})
        assert resp.status_code == 200
        data = resp.json()
        assert data["lifted"] is False and data["held_tasks"] == 0
        assert "pause" not in data["connection"] and data["connection"]["reason"] == "quota_paused"
        assert world.services.tasks.events() == before_events
    world.services.runs.close()


def test_after_lifting_pause_the_app_rechecks_quota_and_repauses_if_limit_remains(tmp_path):
    world = _world(tmp_path, used_percent=100.0)
    _pause_with_limit(world, kind="credits_exhausted", reset_at=None, task_id="HOLD1")
    with TestClient(create_app(services=world.services), base_url="http://localhost") as client:
        resp = client.post("/gui/api/connections/codex_cli/lift-pause", headers=world.auth, json={})
        assert resp.status_code == 200
        conn = resp.json()["connection"]
        assert "pause" not in conn and conn["available"] is False and conn["reason"] == "quota_paused"

        # If the app runs again and still hits the limit, it pauses again.
        world.fake.script.append({"limit": {"kind": "plan_limit", "window": "weekly", "reset_at": LATER,
                                            "reset_source": "app_epoch", "reset_confidence": "high",
                                            "reset_zone": "UTC", "evidence": "still limited"}})
        resumed = world.services.executors.resume_due(task_id="HOLD1")
        assert len(resumed["resumed"]) == 1
        rechecked = client.post("/gui/api/connections/codex_cli/check?retry=1", headers=world.auth, json={}).json()
        assert rechecked["pause"] == {"until": EXPECTED_UNTIL}
    world.services.runs.close()


def test_reading_the_app_again_after_the_lift_starts_no_run_and_its_failure_is_not_a_failed_lift(tmp_path):
    world = _world(tmp_path)
    _pause_with_limit(world)
    asked, real = [], world.services.connections.check

    def check(identifier, **options):
        asked.append((identifier, options))
        if len(asked) == 1:
            raise RuntimeError("raw_secret")
        return real(identifier, **options)

    with TestClient(create_app(services=world.services), base_url="http://localhost") as client:
        world.services.connections.check = check
        runs = world.fake.runs
        broken = client.post("/gui/api/connections/codex_cli/lift-pause", headers=world.auth, json={})
        assert broken.status_code == 200 and "raw_secret" not in broken.text
        assert (broken.json()["lifted"], broken.json()["held_tasks"], broken.json()["connection"]) == (True, 1, None)
        again = client.post("/gui/api/connections/codex_cli/lift-pause", headers=world.auth, json={}).json()
        assert again["lifted"] is False and "pause" not in again["connection"]
        assert asked == [("codex_cli", {"retry": True})] * 2                     # as «Check again» of the page
        assert world.fake.runs == runs
        assert len([e for e in world.services.tasks.events() if e["type"] == "executor.pause_lifted"]) == 1
    world.services.runs.close()


def test_all_four_apps_are_accepted_by_lift_pause_route(tmp_path):
    world = _world(tmp_path)
    calls = []
    world.services.executors.lift_pause = lambda eid, *, actor="user", reason="": (
        calls.append((eid, actor, reason)) or {"executor_id": eid, "lifted": False, "was_open_ended": False,
                                              "was_until": None, "held_tasks": []})
    with TestClient(create_app(services=world.services), base_url="http://localhost") as client:
        for app_id in APP_IDS:
            resp = client.post(f"/gui/api/connections/{app_id}/lift-pause", headers=world.auth, json={})
            assert resp.status_code == 200, app_id
            assert resp.json()["held_tasks"] == 0 and resp.json()["connection"]["id"] == app_id
    assert [eid for eid, actor, _ in calls if actor == "user:gui"] == list(APP_IDS)
    world.services.runs.close()


# --- 2. GUI (Node): visibility, inline confirmation, focus, double-click, errors, i18n ----------------------------


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("language,timed_prefix,no_time,btn_label", [
    ("en", "Paused by a usage limit · until ", "Paused by a usage limit · no end time available", "Lift pause"),
    ("es", "En pausa por un límite de uso · hasta el ", "En pausa por un límite de uso · sin hora de fin conocida", "Quitar pausa"),
])
def test_button_visibility_and_pause_wording_in_both_modes_and_languages(mode, language, timed_prefix, no_time, btn_label):
    out = page(f"const mode = {json.dumps(mode)}, lang = {json.dumps(language)};" + r"""
      const out = {};
      const read = async (key, change) => {
        const data = everything();
        change(data);
        await load(data, mode, lang);
        const codexBox = box("Codex");
        const pauseEl = parts(codexBox, "apps-box-pause")[0];
        out[key] = {
          open: unfolded("Codex"),
          chip: chip("Codex"),
          pauseText: words(pauseEl),
          btn: Boolean(button(codexBox, __BTN__)),
        };
      };
      const setCodex = (data, rowExtra, state = "active") => {
        data.rows = data.rows.map((r) => (r.id === "codex_cli" ? { ...r, ...rowExtra } : r));
        data.states.codex_cli = state;
      };
      await read("timed", (d) => setCodex(d, { available: false, reason: "quota_paused", paused_until: "2030-01-05T07:00:00Z", pause: { until: "2030-01-05T07:00:00Z" } }));
      await read("open_ended", (d) => setCodex(d, { available: false, reason: "quota_paused", paused_until: null, pause: { until: null } }));
      await read("exhausted_no_pause", (d) => setCodex(d, { available: false, reason: "quota_paused", limit: { resets_at: "2030-01-05T07:00:00Z" } }));
      await read("uninstalled", (d) => setCodex(d, { installed: false, available: false, reason: "quota_paused", pause: { until: null } }, "not_installed"));
      await read("inactive_ready", (d) => setCodex(d, { enabled: false, available: false, reason: "quota_paused", pause: { until: null } }, "ready"));
      await read("inactive_paused", (d) => setCodex(d, { enabled: false, available: false, reason: "quota_paused", pause: { until: null } }, "paused"));
      console.log(JSON.stringify(out));
    """.replace("__BTN__", json.dumps(btn_label)))
    assert out["timed"]["open"] is True and out["timed"]["btn"] is True
    assert out["timed"]["chip"].startswith(timed_prefix)
    assert timed_prefix in out["timed"]["pauseText"]
    assert out["open_ended"]["open"] is True and out["open_ended"]["btn"] is True
    assert out["open_ended"]["chip"] == no_time and no_time in out["open_ended"]["pauseText"]
    assert out["exhausted_no_pause"]["btn"] is False and out["exhausted_no_pause"]["pauseText"] is None
    assert out["uninstalled"]["btn"] is False
    assert out["inactive_ready"]["btn"] is False
    assert out["inactive_paused"]["btn"] is False


@needs_node
@pytest.mark.parametrize("language,say", [
    ("en", {"btn": "Lift pause", "confirm": "Yes, lift the pause", "cancel": "Cancel", "ask": "Lift the pause of Codex?",
            "ready": "ready to continue", "repause": "If the usage limit still applies, the app will be paused again.",
            "lifted2": "Pause lifted. 2 waiting jobs are now ready to continue.",
            "lifted1": "Pause lifted. 1 waiting job is now ready to continue.",
            "lifted0": "Pause lifted. No jobs were waiting.",
            "err": "The pause could not be lifted, so the app is still paused."}),
    ("es", {"btn": "Quitar pausa", "confirm": "Sí, quitar la pausa", "cancel": "Cancelar", "ask": "¿Quitar la pausa de Codex?",
            "ready": "quedan listos para seguir", "repause": "Si el límite sigue, la app volverá a quedar en pausa.",
            "lifted2": "Pausa quitada. 2 trabajos en espera quedan listos para seguir.",
            "lifted1": "Pausa quitada. 1 trabajo en espera queda listo para seguir.",
            "lifted0": "Pausa quitada. No había trabajos en espera.",
            "err": "No se pudo quitar la pausa; la app sigue en pausa."}),
])
def test_confirmation_focus_cancel_double_click_success_and_failure(language, say):
    out = page(f"const lang = {json.dumps(language)}, say = {json.dumps(say)};" + r"""
      let focused = null;
      FakeNode.prototype.focus = function () { focused = this; };
      let popups = 0;
      globalThis.confirm = () => { popups += 1; return true; };
      globalThis.alert = () => { popups += 1; };

      const pausedData = () => {
        const d = everything();
        d.rows = d.rows.map((r) => (r.id === "codex_cli"
          ? { ...r, available: false, reason: "quota_paused", paused_until: null, pause: { until: null } } : r));
        return d;
      };
      await load(pausedData(), "simple", lang);
      const codexBox = () => box("Codex");
      const liftBtn = () => button(codexBox(), say.btn);
      const confirmGroup = () => parts(codexBox(), "apps-confirm").find((node) => node.textContent.includes(say.ready));
      const confirmBtn = () => (confirmGroup() ? allElements(confirmGroup()).find((node) => node.localName === "button" && !node.textContent.includes(say.cancel)) : null);
      const cancelBtn = () => (confirmGroup() ? button(confirmGroup(), say.cancel) : null);
      const liftCalls = () => calls.filter((c) => c.includes("/lift-pause"));

      // 1. Click Lift pause -> inline question opens, no popup, no POST yet, focus moves to question.
      liftBtn().emit("click"); await settle();
      const asked = {
        popups,
        posts: liftCalls().length,
        text: words(confirmGroup()), named: confirmGroup()?.getAttribute("aria-label"), yes: words(confirmBtn()),
        focusInConfirm: confirmGroup() ? allElements(confirmGroup()).includes(focused) || focused === confirmGroup() : false,
      };

      // 2. Click Cancel -> closes question, no POST, keeps pause & button, focus returns to Lift pause button.
      focused = null;
      cancelBtn().emit("click"); await settle();
      const cancelled = {
        posts: liftCalls().length,
        hasConfirm: Boolean(confirmGroup()),
        hasBtn: Boolean(liftBtn()),
        focusBackOnBtn: focused === liftBtn(),
      };

      // 3. Failure keeps pause, shows plain sentence without raw server reason, and returns focus to button.
      const usualFetch = globalThis.fetch;
      globalThis.fetch = (path, opts) => String(path).includes("/lift-pause")
        ? Promise.resolve({ ok: false, status: 500, json: async () => ({ detail: { code: "boom", message: "raw_secret", details: { reason: "raw_secret_reason" } } }) })
        : usualFetch(path, opts);
      liftBtn().emit("click"); await settle();
      focused = null;
      confirmBtn().emit("click"); await settle();
      const failed = {
        text: words(codexBox()),
        hasBtn: Boolean(liftBtn()),
        focusOnBtn: focused === liftBtn(),
      };

      // 4. Double click on Confirm sends only ONE POST; on success updates box & moves focus to box title.
      globalThis.fetch = usualFetch;
      hold.add("/gui/api/connections/codex_cli/lift-pause");
      calls.length = 0;
      liftBtn().emit("click"); await settle();
      confirmBtn().emit("click");
      confirmBtn().emit("click");
      const pendingReq = await take("/gui/api/connections/codex_cli/lift-pause");
      await settle();
      const during = { posts: liftCalls().length, disabled: confirmBtn()?.disabled === true };
      hold.delete("/gui/api/connections/codex_cli/lift-pause");
      focused = null;
      pendingReq.answer({ executor_id: "codex_cli", lifted: true, held_tasks: 2, connection: ready("codex_cli") });
      await waitUntil(() => !button(codexBox(), say.btn), 5000, "pause lifted"); await settle();
      const succeeded2 = {
        posts: liftCalls().length,
        open: unfolded("Codex"),
        text: words(codexBox()),
        focusOnTitle: focused === toggle("Codex"),
      };

      // 5. held_tasks = 1 and 0 wording.
      const checkCount = async (count) => {
        await load(pausedData(), "simple", lang);
        server["/gui/api/connections/codex_cli/lift-pause"] = { executor_id: "codex_cli", lifted: true, held_tasks: count, connection: ready("codex_cli") };
        liftBtn().emit("click"); await settle();
        confirmBtn().emit("click");
        await waitUntil(() => !button(codexBox(), say.btn), 5000, "lifted " + count); await settle();
        return words(codexBox());
      };
      const text1 = await checkCount(1), text0 = await checkCount(0);
      console.log(JSON.stringify({ asked, cancelled, failed, during, succeeded2, text1, text0 }));
    """)
    assert out["asked"]["popups"] == 0 and out["asked"]["posts"] == 0
    assert say["ready"] in out["asked"]["text"] and say["repause"] in out["asked"]["text"]
    assert out["asked"]["text"].startswith(say["ask"]) and out["asked"]["named"] == say["ask"] and out["asked"]["yes"] == say["confirm"]
    assert out["asked"]["focusInConfirm"] is True
    assert out["cancelled"] == {"posts": 0, "hasConfirm": False, "hasBtn": True, "focusBackOnBtn": True}
    assert say["err"] in out["failed"]["text"] and "raw_secret" not in out["failed"]["text"]
    assert out["failed"]["hasBtn"] is True and out["failed"]["focusOnBtn"] is True
    assert out["during"] == {"posts": 1, "disabled": True}
    assert out["succeeded2"]["posts"] == 1 and out["succeeded2"]["open"] is True and out["succeeded2"]["focusOnTitle"] is True
    assert say["lifted2"] in out["succeeded2"]["text"]
    assert say["lifted1"] in out["text1"]
    assert say["lifted0"] in out["text0"]


TWO_PAUSED = r"""
      const paused = (id, extra = {}) => ready(id, { available: false, reason: "quota_paused", paused_until: null, pause: { until: null }, ...extra });
      const change = (data, row) => { data.rows = data.rows.map((item) => (item.id === row.id ? row : item)); return data; };
      const ask = async (name) => { button(box(name), "Lift pause").emit("click"); await settle(); };
      const yes = (name) => button(box(name), "Yes, lift the pause");
      const notes = (name) => parts(box(name), "apps-box-pause").map(words).join("");
      const post = (id) => "/gui/api/connections/" + id + "/lift-pause";
      let focused = null;
      FakeNode.prototype.focus = function () { focused = this; };
"""


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_with_two_boxes_open_each_answer_goes_to_its_own_app(mode):
    out = page(TWO_PAUSED + f"const mode = {json.dumps(mode)};" + r"""
      const data = change(change(everything(), paused("codex_cli")), paused("copilot_cli"));
      await load(data, mode);
      for (const name of ["Codex", "Copilot"]) await ask(name);
      hold.add(post("codex_cli")); hold.add(post("copilot_cli"));
      yes("Codex").emit("click"); yes("Copilot").emit("click");
      const codexAsked = await take(post("codex_cli")), copilotAsked = await take(post("copilot_cli")); await settle();
      // the one asked last answers first
      copilotAsked.answer({ lifted: true, held_tasks: 1, connection: ready("copilot_cli") }); await settle();
      const first = { copilot: [chip("Copilot"), notes("Copilot")], codex: [chip("Codex"), notes("Codex")], calls: calls.filter((c) => c.includes("lift-pause")).length };
      codexAsked.answer({ lifted: true, held_tasks: 3, connection: ready("codex_cli") }); await settle();
      console.log(JSON.stringify({ first, last: { copilot: notes("Copilot"), codex: [chip("Codex"), notes("Codex")] } }));
    """)
    waiting = "Paused by a usage limit · no end time available"
    one, three = ("Pause lifted. 1 waiting job is now ready to continue.", "Pause lifted. 3 waiting jobs are now ready to continue.")
    assert out["first"]["copilot"] == ["Ready to use", one] and out["first"]["calls"] == 2
    assert out["first"]["codex"][0] == waiting and "Lifting the pause…" in out["first"]["codex"][1] and one not in out["first"]["codex"][1]
    assert out["last"] == {"copilot": one, "codex": ["Ready to use", three]}


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_an_app_paused_again_keeps_its_button_and_an_answer_without_the_app_is_read_again(mode):
    out = page(TWO_PAUSED + f"const mode = {json.dumps(mode)};" + r"""
      const out = {};
      await load(change(everything(), paused("codex_cli")), mode);
      server[post("codex_cli")] = { lifted: true, held_tasks: 1, connection: paused("codex_cli") };
      await ask("Codex"); focused = null; yes("Codex").emit("click"); await settle(); await settle();
      out.again = { notes: notes("Codex"), focus: focused === button(box("Codex"), "Lift pause") };
      server[post("codex_cli")] = { lifted: true, held_tasks: 0, connection: null };
      server["check:codex_cli"] = ready("codex_cli");
      await ask("Codex"); calls.length = 0; focused = null; yes("Codex").emit("click");
      await waitUntil(() => !button(box("Codex"), "Lift pause"), 5000, "the app read again"); await settle();
      out.read = { chip: chip("Codex"), notes: notes("Codex"), checks: calls.filter((c) => c === "POST check:codex_cli").length, focus: focused === toggle("Codex") };
      console.log(JSON.stringify(out));
    """)
    assert "Paused by a usage limit" in out["again"]["notes"] and "Pause lifted" not in out["again"]["notes"] and out["again"]["focus"] is True
    assert out["read"] == {"chip": "Ready to use", "notes": "Pause lifted. No jobs were waiting.", "checks": 1, "focus": True}


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_an_app_turned_off_or_without_its_accepted_notice_says_the_pause_without_the_button(mode):
    out = page(TWO_PAUSED + f"const mode = {json.dumps(mode)};" + r"""
      const out = {};
      for (const [key, name, extra] of [["off", "Codex", { enabled: false }], ["notice", "Antigravity", { notice_accepted: false }], ["on", "Antigravity", { notice_accepted: true }]]) {
        await load(change(everything(), paused(name === "Codex" ? "codex_cli" : "antigravity_cli", extra)), mode);   // the activation still says «active»
        out[key] = { chip: chip(name), offers: Boolean(button(box(name), "Lift pause")) };
      }
      console.log(JSON.stringify(out));
    """)
    paused = "Paused by a usage limit · no end time available"
    assert out == {"off": {"chip": paused, "offers": False}, "notice": {"chip": paused, "offers": False}, "on": {"chip": paused, "offers": True}}


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_an_app_the_person_added_never_offers_to_lift_a_pause(mode):
    out = page(TWO_PAUSED + f"const mode = {json.dumps(mode)};" + r"""
      const data = everything();
      data.rows.push(paused("mine_cli", { label: "My app" })); data.states.mine_cli = "active";
      server["/gui/api/acp-agents"] = { agents: [{ ...paused("acp-mine"), name: "My live app", label: "My live app", state: "active", executable: "mine", args: [] }] };
      server["/gui/api/cli-recipes"] = { recipes: [{ ...paused("recipe-mine"), name: "My recipe", label: "My recipe", state: "active" }] };
      await load(data, mode); await settle();
      const text = words(root);
      console.log(JSON.stringify({ shown: ["My app", "My live app", "My recipe"].filter((name) => text.includes(name)), offers: text.includes("Lift pause"), panels: parts(root, "apps-box-pause").length }));
    """)
    assert out["shown"] == ["My app", "My live app", "My recipe"] and out["offers"] is False and out["panels"] == 0


@needs_node
def test_lift_pause_texts_and_help_follow_i18n_and_box_hygiene():
    out = run_node(f"""
      import dict from {json.dumps((APPS / "i18n.js").as_uri())};
      import {{ HELP }} from {json.dumps((APPS / "help.js").as_uri())};
      console.log(JSON.stringify({{ en: dict.en, es: dict.es, help: HELP }}));
    """)
    en, es, help_entries = out["en"], out["es"], out["help"]
    new_keys = [k for k in en if "lift_pause" in k or "pause_lifted" in k or "pause_error" in k or k == "ext.apps.chip.quota_paused"]
    assert len(new_keys) >= 10
    for key in new_keys:
        assert key in es, key
        assert sorted(re.findall(r"\{\w+\}", en[key])) == sorted(re.findall(r"\{\w+\}", es[key])), key
        assert not FORBIDDEN_SIMPLE.search(en[key]), (key, en[key])
        assert not FORBIDDEN_SIMPLE.search(es[key]), (key, es[key])
    assert "apps.box_lift_pause" in help_entries and "help.apps.box_lift_pause" in es
    assert len(help_entries["apps.box_lift_pause"]["more"]) == len(es["help.apps.box_lift_pause"]["more"])
    for name in ("agent-box.js", "agent-box-model.js"):
        source = (APPS / name).read_text(encoding="utf-8")
        assert not [app for app in ("claude", "codex", "copilot", "antigravity", "gemini", "openai", "ollama") if app in source.lower()], name
        assert "innerHTML" not in source and "style=" not in source and "<input" not in source and "apiPut" not in source, name
    box_src = (APPS / "agent-box.js").read_text(encoding="utf-8")
    assert 'helpFor("apps.box_lift_pause"' in box_src and 'topic="apps.box_lift_pause"' in box_src


# --- 3. The real page in Edge: 390 px and the keyboard ----------------------------------------------------------------

EDGE_PAUSED = EDGE_PAGE.replace("  const cases = {", """  const cases = {
    paused: { rows: [row("claude_cli"), row("codex_cli", { available: false, reason: "quota_paused", pause: { until: "2027-01-04T15:00:00Z" }, quota: quota(100) }),
      row("codex_acp", { compatible: true, activated: true }), row("copilot_cli", { available: false, reason: "quota_paused", pause: { until: null } }),
      row("antigravity_cli", { installed: false, available: false, reason: "quota_paused", pause: { until: null } })],
      states: ["active", "active", "active", "active", "not_installed"] },""").replace("""  window.fetch = async (path, options = {}) => {
    const url = String(path);
""", """  window.fetch = async (path, options = {}) => {
    const url = String(path);
    if (url.endsWith("/lift-pause")) {   // the first try of Copilot fails
      const id = url.split("/").at(-2); window.lifts.push(id);
      await new Promise((resolve) => setTimeout(resolve, 400));
      if (id === "copilot_cli" && window.lifts.filter((one) => one === id).length === 1)
        return { ok: false, status: 500, json: async () => ({ detail: { code: "boom", message: "raw_secret", details: { reason: "raw_secret" } } }) };
      return reply({ lifted: true, held_tasks: id === "codex_cli" ? 2 : 0, connection: row(id) });
    }
""").replace("window.refreshCalls = []; setCurrentMode", "window.refreshCalls = []; window.lifts = []; setCurrentMode")

EDGE_PAUSED_WALK = EDGE_RUN.split("  const cases = [];")[0] + r"""
  const press = async (key, code) => { for (const type of ["keyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key, code: key,
    windowsVirtualKeyCode: code, nativeVirtualKeyCode: code, ...(type === "keyDown" && key === "Enter" ? { text: "\r" } : {}) }); };
  const enter = () => press("Enter", 13), tab = () => press("Tab", 9);
  const inBox = (app, name) => `document.querySelector('.apps-box[data-agent="${app}"] ${name}')`;
  const lift = (app) => inBox(app, ".apps-box-pause > .apps-actions > .btn"), question = (app) => inBox(app, ".apps-box-pause .apps-confirm");
  const here = (element) => until(`Boolean(${element}) && document.activeElement === ${element}`, "the focus on " + element);
  const text = (element) => evaluate(`${element}?.innerText.trim() ?? null`);
  const cases = [];
  for (const mode of ["simple", "advanced"]) for (const language of ["es", "en"]) {
    const fits = {}, out = { mode, language, fits };
    const look = async (name) => { await new Promise((resolve) => setTimeout(resolve, 150)); fits[name] = await evaluate(measure);
      if (shots) for (const scheme of ["light", "dark"]) {
        await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] });
        const height = await evaluate("document.documentElement.scrollHeight"); await size(390, Math.min(height, 4000));
        writeFileSync(`${shots}/${mode}-${language}-${name}-${scheme}.png`, Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));
        await size(390, 844); } };
    await size(390, 844);
    await evaluate(`window.show("paused", ${JSON.stringify(mode)}, ${JSON.stringify(language)})`);
    await until(`document.querySelectorAll(".apps-box").length === 4 && !document.querySelector(".apps-wait") && Boolean(${lift("codex")}) && Boolean(${lift("copilot")})`, "the two paused boxes");
    out.notInstalled = await evaluate(`${inBox("antigravity", ".apps-box-pause .btn")} === null`);
    out.said = [await text(inBox("codex", ".apps-box-pause .apps-notice")), await text(inBox("copilot", ".apps-box-pause .apps-notice"))];
    await look("paused");
    // by keyboard: from the title to the button, open, cancel, and open again
    await evaluate(`${inBox("codex", ".apps-box-toggle")}.focus()`);
    for (let i = 0; i < 6 && !(await evaluate(`document.activeElement === ${lift("codex")}`)); i++) await tab();
    await here(lift("codex")); await enter();
    await here(`${question("codex")}?.querySelector(".btn")`);
    out.asked = await text(question("codex")); await look("question");
    await tab(); out.second = await evaluate("document.activeElement.innerText.trim()"); await enter(); await here(lift("codex"));
    out.cancelled = await evaluate("window.lifts.length");
    // a double click of the mouse on «Yes» sends one request
    await enter(); await here(`${question("codex")}?.querySelector(".btn")`);
    const { x, y } = await evaluate(`(() => { const el = document.activeElement; el.scrollIntoView({ block: "center" }); const r = el.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; })()`);
    for (const clickCount of [1, 2]) for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount });
    await until(`${question("codex")}?.querySelector(".btn").disabled === true`, "the request"); out.working = await text(`${question("codex")}?.querySelector(".btn")`);
    await here(inBox("codex", ".apps-box-toggle"));
    out.lifted = await text(inBox("codex", ".apps-box-pause")); out.lifts = await evaluate("window.lifts"); await look("lifted");
    // the first try of Copilot fails and the second one works, by keyboard
    await evaluate(`${lift("copilot")}.focus()`); await enter(); await here(`${question("copilot")}?.querySelector(".btn")`); await enter();
    await here(lift("copilot"));
    out.failed = [await text(inBox("copilot", ".apps-box-pause .apps-notice")), await text(inBox("copilot", ".apps-box-pause [role=alert]"))]; await look("failed");
    await enter(); await here(`${question("copilot")}?.querySelector(".btn")`); await enter(); await here(inBox("copilot", ".apps-box-toggle"));
    out.last = await text(inBox("copilot", ".apps-box-pause")); out.raw = await evaluate("document.body.innerText.includes('raw_secret')");
    cases.push(out);
  }
  console.log(JSON.stringify({ problems, cases }));
} finally { ws?.close(); await closeEdge(browser, port); }
"""


@needs_node
@needs_edge
def test_in_edge_the_pause_is_lifted_by_keyboard_at_390_px(tmp_path):
    out = run_edge(tmp_path / "edge-profile", page=EDGE_PAUSED, walk=EDGE_PAUSED_WALK)
    say = {"en": {"until": "Paused by a usage limit · until ", "no_end": "Paused by a usage limit · no end time available", "ask": "Lift the pause of Codex?",
                  "cancel": "Cancel", "working": "Lifting the pause…", "lifted": "Pause lifted. 2 waiting jobs are now ready to continue.",
                  "error": "The pause could not be lifted, so the app is still paused.", "none": "Pause lifted. No jobs were waiting."},
           "es": {"until": "En pausa por un límite de uso · hasta el ", "no_end": "En pausa por un límite de uso · sin hora de fin conocida", "ask": "¿Quitar la pausa de Codex?",
                  "cancel": "Cancelar", "working": "Quitando la pausa…", "lifted": "Pausa quitada. 2 trabajos en espera quedan listos para seguir.",
                  "error": "No se pudo quitar la pausa; la app sigue en pausa.", "none": "Pausa quitada. No había trabajos en espera."}}
    assert out["problems"] == [] and len(out["cases"]) == 4
    for case in out["cases"]:
        words = say[case["language"]]
        assert case["notInstalled"] is True and case["said"][0].startswith(words["until"]) and case["said"][1] == words["no_end"], case
        assert case["asked"].startswith(words["ask"]) and case["second"] == words["cancel"] and case["cancelled"] == 0, case
        assert case["working"] == words["working"] and case["lifted"] == words["lifted"] and case["lifts"] == ["codex_cli"], case
        assert case["failed"] == [words["no_end"], words["error"]] and case["last"] == words["none"] and case["raw"] is False, case
        assert set(case["fits"]) == {"paused", "question", "lifted", "failed"}
        for name, seen in case["fits"].items():
            assert seen["overflow"] <= 0 and seen["wide"] == 0 and seen["small"] == [] and seen["controls"] > 5, (name, seen)
