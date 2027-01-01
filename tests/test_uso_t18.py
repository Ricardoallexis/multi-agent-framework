# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""USO-T18: the quota of the apps is read again while the server stays open; the apps are not detected again."""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from multiagent.gui import STATIC_DIR
from multiagent.services import connections as connections_module
from multiagent.services import usage as usage_module
from multiagent.sessions.usage_sources import PlanObservation, RateWindow
from session_fixtures import make_services, make_stores
from test_connections import fixture
from tests.test_gui9_launch import DOM_PRELUDE
from tests.test_gui_executor_send_approves import scene
from test_usage_services import build

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
START = datetime(2026, 11, 18, 21, 0, tzinfo=timezone.utc)
NAMES = {"claude_cli": "claude", "codex_cli": "codex", "copilot_cli": "copilot", "antigravity_cli": "antigravity"}


def _iso(moment):
    return moment.isoformat().replace("+00:00", "Z")


@pytest.fixture
def world():
    """The service with a clock that moves, a quota per app that a test changes, and a count of what was asked."""
    service = fixture()
    box = SimpleNamespace(service=service, now=START, detected=0, asked=[], hold={}, quota={
        name: {"used": 10, "resets": START + timedelta(days=2)} for name in NAMES.values()})
    detect = service.detector

    def detector(**kwargs):
        box.detected += 1
        return detect(**kwargs)

    def plan(app):
        box.asked.append(app)
        if app in box.hold:
            assert box.hold[app].wait(10)
        quota = box.quota[app]
        if isinstance(quota, Exception):
            raise quota
        if quota is None:
            return {"app": app, "status": "not_available", "windows": [], "source": None}
        return {"app": app, "status": "ok", "source": {"kind": "synthetic", "observed_at": _iso(box.now)},
                "windows": [{"window": "five_hour", "used_percent": quota["used"], "resets_at": _iso(quota["resets"])}]}

    def plans():
        found = {"apps": [plan(app) for app in NAMES.values()]}
        box.asked.clear()                              # the measurement itself is not a renewal
        return found

    service.detector, service.clock = detector, lambda: box.now
    service._services.usage = SimpleNamespace(plans=plans, plan=plan)

    def rows():
        answer = service.list()
        box.renewing = answer["quota_renewing"]
        return {row["id"]: row for row in answer["connections"]}

    def settled():
        deadline = time.monotonic() + 10
        while True:
            while service._quota_reads:
                assert time.monotonic() < deadline, "a reading never ended"
                time.sleep(0.005)
            answer = rows()
            assert time.monotonic() < deadline, "a reading never settled"
            if not service._quota_reads:
                return answer

    box.rows, box.settled = rows, settled
    return box


def _used(row):
    return [window["used_percent"] for window in row["quota"]["windows"]]


def test_an_app_whose_limit_ended_can_be_chosen_at_once(world):
    world.quota["codex"] = {"used": 100, "resets": START + timedelta(minutes=90)}
    before = world.rows()["codex_cli"]
    assert (before["available"], before["reason"], before["limit"]["code"]) == (False, "quota_paused", "limit_reached")

    world.now = START + timedelta(minutes=89)          # not yet: nothing is asked for it, whatever the age of the others
    world.settled()
    assert not world.service._quota_reads
    world.asked.clear()
    assert world.rows()["codex_cli"]["available"] is False and "codex" not in world.asked

    world.now = START + timedelta(minutes=91)
    world.quota["codex"] = {"used": 2, "resets": world.now + timedelta(hours=5)}
    after = world.rows()["codex_cli"]                  # this same answer has it, with no second try
    assert (after["available"], after["reason"], after["limit"] if "limit" in after else None) == (True, None, None)
    assert _used(after) == [2] and after["quota"]["observed_at"] == _iso(world.now)
    assert world.detected == 1                         # nothing was looked for again


@pytest.mark.parametrize("asked_after,then_after", [
    (timedelta(minutes=89), timedelta(minutes=91)),
    (timedelta(minutes=89, seconds=30), timedelta(minutes=90, seconds=10)),
])
def test_a_reading_started_before_the_limit_ended_does_not_keep_the_app_paused(world, asked_after, then_after):
    world.quota["codex"] = {"used": 100, "resets": START + timedelta(minutes=90)}
    assert world.rows()["codex_cli"]["available"] is False

    entered, release = threading.Event(), threading.Event()
    real_plan = world.service._services.usage.plan

    def held_plan(app):
        result = real_plan(app)
        if app == "codex" and not release.is_set():
            entered.set()
            assert release.wait(10)                    # the old quota (100) is already read; the thread only finishes late
        return result

    world.service._services.usage.plan = held_plan
    world.now = START + asked_after
    world.rows()
    assert entered.wait(10)                            # the old reading started before the reset, holding 100%

    pending = world.service._quota_reads["codex_cli"]
    wait_pending = pending.wait
    pending.wait = lambda timeout=None: (release.set(), wait_pending(timeout))[1]

    world.now = START + then_after
    world.quota["codex"] = {"used": 2, "resets": world.now + timedelta(hours=5)}
    world.asked.clear()
    after = world.rows()["codex_cli"]                  # waits for the old reading, then reads once more in this same answer
    assert (after["available"], after["reason"], after.get("limit")) == (True, None, None)
    assert _used(after) == [2] and after["quota"]["observed_at"] == _iso(world.now)
    assert world.asked.count("codex") == 1
    assert "codex_cli" not in world.service._quota_reads
    world.settled()


def test_a_second_reading_still_running_at_the_deadline_reports_renewing(world, monkeypatch):
    world.quota["codex"] = {"used": 100, "resets": START + timedelta(minutes=90)}
    assert world.rows()["codex_cli"]["available"] is False

    entered, release = threading.Event(), threading.Event()
    real_plan = world.service._services.usage.plan

    def held_plan(app):
        result = real_plan(app)
        if app == "codex" and not release.is_set():
            entered.set()
            assert release.wait(10)
        return result

    world.service._services.usage.plan = held_plan
    world.now = START + timedelta(minutes=89)
    world.rows()
    assert entered.wait(10)

    clock_value = [100.0]
    monkeypatch.setattr(connections_module, "time", SimpleNamespace(monotonic=lambda: clock_value[0], sleep=time.sleep))
    pending = world.service._quota_reads["codex_cli"]
    wait_pending = pending.wait

    def finish_old_then_hold_second(timeout=None):
        release.set()
        done = wait_pending(timeout)
        world.hold["codex"] = threading.Event()
        clock_value[0] = 200.0                         # deadline is over: the second reading is still running
        return done

    pending.wait = finish_old_then_hold_second
    world.now = START + timedelta(minutes=91)
    world.quota["codex"] = {"used": 2, "resets": world.now + timedelta(hours=5)}
    world.asked.clear()
    still_paused = world.rows()["codex_cli"]
    assert still_paused["available"] is False and world.renewing is True
    assert world.asked.count("codex") == 1
    world.hold["codex"].set()
    after = world.settled()["codex_cli"]
    assert after["available"] is True and world.renewing is False and _used(after) == [2]


def test_a_reading_finished_after_the_limit_started_before_it_does_not_block_the_next_visit(world):
    world.quota["codex"] = {"used": 100, "resets": START + timedelta(minutes=90)}
    assert world.rows()["codex_cli"]["available"] is False

    entered, release = threading.Event(), threading.Event()
    real_plan = world.service._services.usage.plan

    def held_plan(app):
        result = real_plan(app)
        if app == "codex" and not release.is_set():
            entered.set()
            assert release.wait(10)
        return result

    world.service._services.usage.plan = held_plan
    world.now = START + timedelta(minutes=89, seconds=30)
    world.rows()
    assert entered.wait(10)
    pending = world.service._quota_reads["codex_cli"]
    world.now = START + timedelta(minutes=90, seconds=5)
    release.set()
    assert pending.wait(10)                            # the old reading ended after the limit, leaving 100%

    world.now = START + timedelta(minutes=90, seconds=10)
    world.quota["codex"] = {"used": 2, "resets": world.now + timedelta(hours=5)}
    world.asked.clear()
    after = world.rows()["codex_cli"]
    assert after["available"] is True and _used(after) == [2] and world.asked.count("codex") == 1
    world.settled()


@pytest.mark.parametrize("app", ["claude", "codex", "agy"])
def test_the_answer_the_usage_service_kept_is_enough_for_the_second_reading(world, tmp_path, monkeypatch, app):
    """With the real usage service: its kept answer (60 s, or 180 s for Claude) still says 100 %, but its reset has passed."""
    reset, calls, entered, release = START + timedelta(minutes=90), [], threading.Event(), threading.Event()

    def old(now):
        calls.append(now)
        if len(calls) == 2:                            # the reading of minute 89:30 ends late
            entered.set()
            assert release.wait(10)
        return PlanObservation(app, "synthetic", now, windows=(RateWindow("five_hour", 100.0, reset, 300, "app_epoch"),))

    def old_agy(argv, timeout):
        old(world.now)
        return 0, f"Gemini Models\tFive Hour Limit Remaining\t0%\t{_iso(reset)}\n"

    services = make_services(make_stores(tmp_path), mock_mode=False, usage_copilot_cache_file=tmp_path / "no-cache.json",
                             gui_session_sources=["claude", "codex", "copilot", "antigravity"])
    usage = services.usage
    try:
        usage.clock = lambda: world.now
        usage.claude_runner = usage.codex_runner = lambda exe, now: (old(now), None)
        usage.agy_runner = old_agy
        monkeypatch.setattr(usage_module.shutil, "which", lambda name: str(tmp_path / f"{name}.exe") if name == app else None)
        monkeypatch.setattr(usage_module, "time", SimpleNamespace(monotonic=lambda: (world.now - START).total_seconds()))
        world.service._services.usage = usage
        row = {"claude": "claude_cli", "codex": "codex_cli", "agy": "antigravity_cli"}[app]
        before = world.rows()[row]
        assert before["available"] is False and _used(before) == [100]

        world.now = START + timedelta(minutes=89, seconds=30)
        world.rows()
        assert entered.wait(10)
        pending = world.service._quota_reads[row]
        wait_pending = pending.wait
        pending.wait = lambda timeout=None: (release.set(), wait_pending(timeout))[1]
        world.now = START + timedelta(minutes=90, seconds=10)
        after = world.rows()[row]
        assert (after["available"], after["reason"], after.get("limit")) == (True, None, None) and _used(after) == [None]
        assert len(calls) == 2                         # the app itself was not started a third time
        world.settled()
    finally:
        release.set()
        services.runs.close()


@pytest.mark.parametrize("given_by", ["window", "pause"])
def test_a_reset_time_that_keeps_moving_is_not_read_on_every_visit(world, given_by):
    moving = {"until": START + timedelta(minutes=10)}
    if given_by == "window":
        world.quota["codex"] = {"used": 100, "resets": moving["until"]}
    else:
        world.service._services.executors.status = lambda: {"executors": [
            {"executor_id": "codex_cli", "enabled": True, "pause_reason": "limit", "paused_until": _iso(moving["until"])}]}
    assert world.rows()["codex_cli"]["available"] is False

    world.now = START + timedelta(minutes=11)
    for _ in range(5):                                 # every answer gives a time that has passed by the next visit
        moving["until"] = world.now + timedelta(seconds=2)
        world.quota["codex"]["resets"] = moving["until"]
        assert world.rows()["codex_cli"]["available"] is False
        world.now += timedelta(seconds=10)
    assert world.asked.count("codex") == 1
    world.now += timedelta(seconds=11)
    world.rows()
    assert world.asked.count("codex") == 2


def test_several_apps_with_an_old_reading_share_one_time_limit(world, monkeypatch):
    for app in ("claude", "codex"):
        world.quota[app] = {"used": 100, "resets": START + timedelta(minutes=90)}
    world.rows()
    old = {app: (threading.Event(), threading.Event()) for app in ("claude", "codex")}
    real_plan = world.service._services.usage.plan

    def held_plan(app):
        result = real_plan(app)
        if app in old and not old[app][1].is_set():
            old[app][0].set()
            assert old[app][1].wait(10)
        return result

    world.service._services.usage.plan = held_plan
    clock, waited = [0.0], []

    class Timed(threading.Event):
        """The old readings take 5 s and 4 s; the ones after them never end inside the answer. No real time passes."""

        def wait(self, timeout=None):
            waited.append(timeout)
            if len(waited) > 2:
                clock[0] += timeout
                return self.is_set()
            app, seconds = (("claude", 5.0), ("codex", 4.0))[len(waited) - 1]
            clock[0] += seconds
            old[app][1].set()
            done = super().wait(10)
            world.hold[app] = threading.Event()
            return done

    monkeypatch.setattr(connections_module, "threading", SimpleNamespace(Event=Timed, Thread=threading.Thread))
    monkeypatch.setattr(connections_module, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=time.sleep))
    world.now = START + timedelta(minutes=89)
    world.rows()
    assert waited == [] and all(entered.wait(10) for entered, _ in old.values())
    world.now = START + timedelta(minutes=91)
    rows = world.rows()
    assert waited == [12.0, 7.0, 3.0, 0.0] and clock[0] == connections_module.APP_TIME_LIMIT_SECONDS
    assert world.renewing is True and not any(rows[name]["available"] for name in ("claude_cli", "codex_cli"))
    for hold in world.hold.values():
        hold.set()
    world.settled()


def test_an_old_quota_is_read_again_without_making_anybody_wait(world):
    world.rows()
    world.now += timedelta(minutes=4)
    world.quota["claude"]["used"] = 55
    assert _used(world.rows()["claude_cli"]) == [10] and world.asked == [] and world.renewing is False

    world.now += timedelta(minutes=2)
    world.hold["claude"] = threading.Event()
    known = world.rows()
    assert _used(known["claude_cli"]) == [10] and world.renewing is True      # what is known, at once
    world.rows()
    assert world.asked.count("claude") == 1                                  # one reading at a time
    world.hold["claude"].set()
    renewed = world.settled()
    assert _used(renewed["claude_cli"]) == [55] and world.renewing is False
    assert renewed["claude_cli"]["checked_at"] == known["claude_cli"]["checked_at"]     # the app was not measured again
    assert world.detected == 1 and sorted(set(world.asked)) == sorted(NAMES.values())


def test_a_quota_that_could_not_be_read_at_the_start_arrives_later(world):
    world.quota["claude"] = None
    assert world.rows()["claude_cli"]["quota"]["windows"] == []
    world.quota["claude"] = {"used": 30, "resets": START + timedelta(hours=5)}
    world.now += timedelta(minutes=6)
    world.rows()
    assert _used(world.settled()["claude_cli"]) == [30]


@pytest.mark.parametrize("failure", [None, RuntimeError("synthetic")])
def test_a_reading_that_fails_keeps_what_was_known(world, failure):
    first = world.rows()
    world.quota = {app: failure for app in world.quota}
    world.now += timedelta(minutes=6)
    world.rows()
    after = world.settled()
    for identifier in NAMES:
        assert (after[identifier]["available"], after[identifier]["quota"]) == (first[identifier]["available"], first[identifier]["quota"])
    world.asked.clear()
    world.rows()
    assert world.asked == []                           # a failure is not asked again on every visit


def test_a_limit_that_ended_in_an_app_with_no_reading_does_not_block_it_for_ever(world):
    world.quota["codex"] = {"used": 100, "resets": START + timedelta(minutes=10)}
    world.rows()
    world.now += timedelta(minutes=11)
    world.quota["codex"] = None
    row = world.rows()["codex_cli"]
    assert row["available"] is True and row["reason"] is None and row["quota"]["windows"] == []


def test_a_known_answer_that_shows_a_limit_already_over_is_not_used_as_fresh(world):
    world.quota["codex"] = {"used": 100, "resets": START + timedelta(seconds=20)}
    world.rows()
    world.now += timedelta(seconds=19)
    assert world.service.fresh_snapshot() is not None
    world.now += timedelta(seconds=2)
    world.quota["codex"] = {"used": 1, "resets": world.now + timedelta(hours=5)}
    assert world.service.fresh_snapshot() is None       # whoever asked (an office, a launch) measures instead
    assert world.rows()["codex_cli"]["available"] is True and world.service.fresh_snapshot() is not None


def test_a_limit_that_only_seems_over_is_not_asked_on_every_visit(world):
    world.quota["codex"] = {"used": 100, "resets": START + timedelta(minutes=10)}
    world.rows()
    world.now += timedelta(minutes=11)                 # the reading still says the same, with a time that has passed
    assert world.rows()["codex_cli"]["available"] is False
    world.rows()
    assert world.asked.count("codex") == 1
    world.now += timedelta(seconds=61)
    world.rows()
    assert world.asked.count("codex") == 2


def test_somebody_who_measured_meanwhile_wins(world):
    world.rows()
    world.now += timedelta(minutes=6)
    world.hold["codex"] = threading.Event()
    world.rows()
    deadline = time.monotonic() + 5
    while "codex" not in world.asked and time.monotonic() < deadline:
        time.sleep(0.005)
    newest = {**world.service._last["codex_cli"], "checked_at": _iso(world.now), "version": "9.9.9"}
    with world.service._state_lock:
        world.service._last["codex_cli"] = newest
    world.hold["codex"].set()
    assert world.settled()["codex_cli"]["version"] == "9.9.9"


def test_nothing_is_read_without_the_yes_to_search_or_when_the_server_ends(world):
    world.rows()
    world.now += timedelta(minutes=6)
    world.service._closing = True
    assert world.service._renew_quotas() is False and world.asked == []
    world.service._closing = False
    world.service.require_discovery_consent = True
    assert world.service._renew_quotas() is False and world.asked == []


def test_the_usage_service_reads_one_app(tmp_path, monkeypatch):
    services = build(tmp_path)
    built = []
    monkeypatch.setattr(services.usage, "_plan_claude", lambda config, now: built.append("claude") or {"app": "claude", "status": "ok"})
    monkeypatch.setattr(services.usage, "_plan_codex", lambda config, now: built.append("codex") or {"app": "codex", "status": "ok"})
    assert services.usage.plan("codex") == {"app": "codex", "status": "ok"} and built == ["codex"]
    monkeypatch.setattr(services.usage, "_enabled", lambda: ("claude",))
    assert services.usage.plan("codex") == {"app": "codex", "status": "disabled"} and built == ["codex"]


# --- the page --------------------------------------------------------------------------------------------------------

def run_node(script):
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_the_page_asks_again_only_while_the_quota_is_being_read():
    out = run_node(f"""
      const {{ readRenewing, RENEW_TRIES }} = await import({json.dumps((STATIC_DIR / "js" / "renewing-read.js").as_uri())});
      const wait = globalThis.setTimeout; globalThis.setTimeout = (run) => wait(run, 1);
      const pause = (ms) => new Promise((resolve) => wait(resolve, ms));
      let answers = [], asked = 0;
      globalThis.fetch = async () => {{
        asked += 1; const next = answers.length > 1 ? answers.shift() : answers[0];
        if (next === "down") throw new TypeError("network");
        return new Response(JSON.stringify(next), {{ status: 200, headers: {{ "Content-Type": "application/json" }} }});
      }};
      const run = async (list, expected, stopFirst = false) => {{
        answers = list; asked = 0; const got = [], failed = [];
        const stop = readRenewing("/gui/api/connections", "token", (data) => got.push(data.n), () => failed.push(1));
        if (stopFirst) stop();
        for (const end = performance.now() + 10000; asked < expected && performance.now() < end;) await pause(5);
        await pause(120);                                             // and nothing more is asked
        const result = [got, failed.length, asked]; stop(); return result;
      }};
      console.log(JSON.stringify({{
        once: await run([{{ n: 1 }}], 1),
        until: await run([{{ n: 1, quota_renewing: true }}, {{ n: 2, quota_renewing: true }}, {{ n: 3 }}], 3),
        first_down: await run(["down"], 1),
        later_down: await run([{{ n: 1, quota_renewing: true }}, "down"], 2),
        never_ends: (await run([{{ n: 1, quota_renewing: true }}], RENEW_TRIES + 1))[2] - RENEW_TRIES,
        stopped: await run([{{ n: 1, quota_renewing: true }}], 1, true) }}));
    """)
    assert out == {"once": [[1], 0, 1], "until": [[1, 2, 3], 0, 3], "first_down": [[], 1, 1], "later_down": [[1], 0, 2],
                   "never_ends": 1, "stopped": [[], 0, 1]}


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_the_menu_of_a_page_open_for_hours_lets_the_person_choose_the_app_again(mode):
    out = scene("""
      const limited = { id: "codex_cli", enabled: true, available: false, reason: "quota_paused",
        limit: { code: "limit_reached", resets_at: "2026-11-18T22:31:00Z", target: "codex_cli", suggestions: [] },
        quota: { windows: [{ window: "five_hour", used_percent: 100, resets_at: "2026-11-18T22:31:00Z" }] } };
      const claude = { id: "claude_cli", enabled: true, available: true };
      api.connections = [claude, limited];
      api.executors = [{ executor_id: "claude_cli", available: true, models: ["one"], efforts: [] }, ...codexOptions()];
      const root = await mount("en", MODE);
      if (MODE === "advanced") await openExecutor(root, "claude_cli", "one");
      const row = () => allElements(root).find((node) => node.getAttribute?.("data-executor") === "codex_cli");
      await waitUntil(() => Boolean(byId(root, "ns-executor-trigger")) && Boolean(row()), 5000, "the menu");
      const before = [row().getAttribute("aria-disabled"), row().textContent.includes("Usage limit reached")];
      const reads = calls.filter((call) => call.path === "/gui/api/connections").length;
      api.connections = [claude, codex(2)];                         // the limit ended while the page was open
      click(byId(root, "ns-executor-trigger"));
      await waitUntil(() => row()?.getAttribute("aria-disabled") !== "true", 5000, "Codex can be chosen");
      console.log(JSON.stringify({ before, limit: row().textContent.includes("Usage limit reached"), quota: row().textContent.includes("2 % used"),
        reads: calls.filter((call) => call.path === "/gui/api/connections").length - reads }));
      render(null, root);
    """.replace("MODE", json.dumps(mode)))
    assert out == {"before": ["true", True], "limit": False, "quota": True, "reads": 1}


@needs_node
def test_a_late_list_of_apps_does_not_replace_the_one_read_after_it():
    out = scene("""
      api.connections = [codex(2)];
      api.executors = codexOptions();
      const root = await mount("en", "simple");
      const trigger = () => byId(root, "ns-executor-trigger");
      await waitUntil(() => (trigger()?.textContent || "").includes("gpt-test"), 5000, "the page is ready");
      const late = []; let reads = 0;
      api.routes["GET /gui/api/composer/executors"] = () => { reads += 1; return reads === 1
        ? new Promise((resolve) => late.push(() => resolve(reply({ executors: [] })))) : reply({ executors: [{ ...codexOptions()[0], models: ["gpt-test", "gpt-new"] }] }); };
      const models = () => allElements(root).filter((node) => node.localName === "input" && node.getAttribute("data-kind") === "model").map((node) => node.getAttribute("data-value"));
      click(trigger()); await pause(40); click(trigger()); await pause(40); click(trigger());
      await waitUntil(() => reads === 2, 5000, "both readings: " + reads);
      await waitUntil(() => models().includes("gpt-new"), 5000, "the last list");      // UX-T33: the models of the chosen app are open from the start
      late[0](); await pause(120);
      console.log(JSON.stringify(models()));
      render(null, root);
    """)
    assert out == ["gpt-test", "gpt-new"]
