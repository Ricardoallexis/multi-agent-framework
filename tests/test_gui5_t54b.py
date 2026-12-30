# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T54b: «Apps and models» shows cards at once the first time too.

The apps are measured once at server start in the background, each app is complete as soon as its own measurement ends,
an app that is too slow is cut off without holding back the others, the last result is saved for the next start and the
apps are never measured twice. Doubles stand in for the CLIs and the quota reader: no real program starts.
"""
from __future__ import annotations

import http.server
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from multiagent.executors import process
from multiagent.gui import STATIC_DIR
from multiagent.services import connections as connections_module
from multiagent.services.connections import APPS as IDS_OF_APPS, ConnectionServices
from multiagent.setup import detect as detection
from edge_gate import EDGE, needs_edge
from test_executor_activations import FakeDetector
from test_gui5_t35 import APPS, _activate, get, make_env
from test_setup_detect import measure, probes  # noqa: F401  (``probes`` is a fixture)
from tests.test_gui9_launch import DOM_PRELUDE

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
APPS_JS = STATIC_DIR / "extensions" / "apps"
JS = STATIC_DIR / "js"
CANONICAL = ("claude", "codex", "copilot", "agy")


class _AssetServer(http.server.ThreadingHTTPServer):
    # Edge loads the module graph in parallel; the default backlog of five can reset connections under load.
    request_queue_size = 128
    daemon_threads = True


# --- doubles ----------------------------------------------------------------------------------------------------------------

def timed_out_fact(app):
    return {"app": app, "detection": "timed_out", "executable_found": None, "version": None, "version_result": "timed_out",
            "session": {"state": "unknown", "message": "cannot be checked"}}


def wait_for(condition, seconds=15.0):
    """Poll ``condition`` until it holds (a deadline, never a fixed wait)."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


class EventDetector(FakeDetector):
    """The shape of ``setup.detect.detect`` with its two new keywords: each app is announced when its own measurement ends.

    ``gates``: an app listed there answers only when its gate is set (and is announced after the others); ``delays`` only
    widen the overlap between callers, nothing asserts on them. ``entered`` is set when a call starts, ``announced[app]`` when
    that app was announced and ``done`` when the call returns.
    """

    def __init__(self, delays=None, timed_out=(), gates=None):
        super().__init__()
        self.delays = {"claude": 0.0, "codex": 0.0, "copilot": 0.0, "agy": 0.0, **(delays or {})}
        self.timed_out = set(timed_out)
        self.gates = dict(gates or {})
        self.lingering: set[str] = set()                 # apps whose cut-off probe is «still running» (tests fill and clear it)
        self.kwargs: list[dict] = []
        self.entered = threading.Event()
        self.announced = {app: threading.Event() for app in CANONICAL}
        self.done = threading.Event()

    def timed_out_probes_running(self):
        return frozenset(self.lingering)

    def __call__(self, *, on_app_done=None, app_timeout_seconds=None, **kwargs):
        self.kwargs.append({"on_app_done": on_app_done is not None, "app_timeout_seconds": app_timeout_seconds, **kwargs})
        self.calls += 1
        self.entered.set()
        self.done.clear()
        started = time.perf_counter()
        for app in sorted(CANONICAL, key=lambda name: (name in self.gates, self.delays[name])):
            if app in self.gates:
                self.gates[app].wait(30)
            time.sleep(max(0.0, self.delays[app] - (time.perf_counter() - started)))
            fact = dict(timed_out_fact(app) if app in self.timed_out else self.apps[app])
            if on_app_done is not None:
                on_app_done(fact)
            self.announced[app].set()
        facts = [timed_out_fact(app) if app in self.timed_out else self.apps[app] for app in CANONICAL]
        self.done.set()
        return {"contexts": {"packaged_process": {"state": "measured", "apps": facts}}}


def event_env(tmp_path, **detector_options):
    world = make_env(tmp_path)
    detector = EventDetector(**detector_options)
    world.services.connections.detector = detector
    world.services.executor_activations.detector = world.services.connections.shared_detector(detector)
    world.services.connections.background_check_on_start = True
    world.detector = detector
    return world


# --- detect.py: time per step, the time limit and one notice per app -----------------------------------------------------------

def test_every_step_reports_how_long_it_took(probes):
    events = []
    measure(probes, after_step=events.append)
    assert events and all(isinstance(event["elapsed_seconds"], float) and event["elapsed_seconds"] >= 0 for event in events)


def fake_app(monkeypatch, slow, gate):
    """``detect._app`` where ``slow`` waits for ``gate`` (or 5 s) and every other app answers at once."""
    def app(name, cwd, declared_path, steps):
        if name == slow:
            gate.wait(5)
        return {"app": name, "detection": "detected", "executable_found": True, "version": "1.0.0", "version_result": "observed",
                "session": {"state": "signed_in"}}

    monkeypatch.setattr(detection, "_app", app)


def test_each_app_is_announced_when_its_own_measurement_ends_and_the_slow_one_holds_back_nobody(tmp_path, monkeypatch):
    gate = threading.Event()
    fake_app(monkeypatch, "claude", gate)
    heard: list[tuple[str, bool]] = []

    def listener(fact):
        heard.append((fact["app"], gate.is_set()))      # was the slow app still held when this one was announced?
        if len(heard) == 2:
            gate.set()                                  # only now the slow app may finish

    report = detection.detect(cwd=tmp_path, system="Windows", include_requirements=False, parallel_apps=True,
                              on_app_done=listener)
    assert sorted(name for name, _ in heard[:2]) == ["codex", "copilot"] and heard[2][0] == "claude"   # the slow one is last
    assert [held for _, held in heard[:2]] == [False, False]                         # announced while the slow one was held
    assert [fact["app"] for fact in report["contexts"]["user_console"]["apps"]] == ["claude", "codex", "copilot"]


def test_an_app_past_its_time_limit_reads_timed_out_and_the_others_are_not_held_back(tmp_path, monkeypatch):
    gate = threading.Event()
    fake_app(monkeypatch, "claude", gate)
    heard = []
    try:
        report = detection.detect(cwd=tmp_path, system="Windows", include_requirements=False, parallel_apps=True,
                                  app_timeout_seconds=0.3, on_app_done=heard.append)
        returned_held = not gate.is_set()                # it came back while the slow app was still held: the limit cut it
    finally:
        gate.set()
    apps = {fact["app"]: fact for fact in report["contexts"]["user_console"]["apps"]}
    assert returned_held
    assert apps["claude"]["detection"] == "timed_out" and apps["claude"]["version_result"] == "timed_out"
    assert apps["claude"]["time_limit_seconds"] == 0.3 and apps["claude"]["version"] is None
    assert apps["codex"]["detection"] == apps["copilot"]["detection"] == "detected"
    assert sorted(fact["app"] for fact in heard[:2]) == ["codex", "copilot"] and heard[-1]["app"] == "claude" \
        and heard[-1]["detection"] == "timed_out"


def test_the_apps_cut_off_by_the_limit_are_listed_while_their_probe_still_runs(tmp_path, monkeypatch):
    gate = threading.Event()
    fake_app(monkeypatch, "claude", gate)
    assert detection.timed_out_probes_running() == frozenset()
    try:
        report = detection.detect(cwd=tmp_path, system="Windows", include_requirements=False, parallel_apps=True,
                                  app_timeout_seconds=0.2)
        assert {fact["app"]: fact["detection"] for fact in report["contexts"]["user_console"]["apps"]}["claude"] == "timed_out"
        assert detection.timed_out_probes_running() == frozenset({"claude"})      # its probe is still running behind the limit
    finally:
        gate.set()
    assert wait_for(lambda: detection.timed_out_probes_running() == frozenset())  # it ended: the list clears itself
    detection.detect(cwd=tmp_path, system="Windows", include_requirements=False, parallel_apps=True)   # no limit: nothing listed
    assert detection.timed_out_probes_running() == frozenset()


def test_a_single_app_has_the_time_limit_too_and_a_failing_listener_changes_nothing(tmp_path, monkeypatch):
    gate = threading.Event()
    fake_app(monkeypatch, "claude", gate)

    def broken(fact):
        raise RuntimeError("listener failed")

    try:
        report = detection.detect(cwd=tmp_path, system="Windows", include_requirements=False, app="claude",
                                  app_timeout_seconds=0.2, on_app_done=broken)
    finally:
        gate.set()
    assert [fact["detection"] for fact in report["contexts"]["user_console"]["apps"]] == ["timed_out"]


def test_without_the_new_options_the_measurement_is_as_before(tmp_path, monkeypatch):
    fake_app(monkeypatch, "none", threading.Event())
    heard = []
    report = detection.detect(cwd=tmp_path, system="Windows", include_requirements=False, on_app_done=heard.append)
    assert [fact["app"] for fact in heard] == [fact["app"] for fact in report["contexts"]["user_console"]["apps"]]
    assert detection.detect(cwd=tmp_path, system="Windows", include_requirements=False)["contexts"]["user_console"]["state"] == "measured"


# --- the measurement at server start ----------------------------------------------------------------------------------------

def test_the_server_answers_before_the_measurement_ends_and_each_app_arrives_by_itself(tmp_path):
    gate = threading.Event()
    world = event_env(tmp_path, gates={"claude": gate})
    try:
        with world.client:
            assert not world.detector.done.is_set()             # the start did not wait for the apps: the measurement is still under way
            assert wait_for(lambda: all(world.detector.announced[name].is_set() for name in ("codex", "copilot", "agy")))
            names = ("codex_cli", "copilot_cli", "antigravity_cli")
            assert wait_for(lambda: all(get(world, "/connections?cached=1").json()["connections"][index]["measured"]
                                        for index in (4, 6, 7)))                   # each one arrived by itself
            rows = {row["id"]: row for row in get(world, "/connections?cached=1").json()["connections"]}
            assert [rows[name]["measured"] for name in names] == [True] * 3
            assert rows["claude_cli"]["measured"] is False      # the slow app is still being measured: the others are not held back
            answer = {}
            asker = threading.Thread(target=lambda: answer.update(row=world.client.post(
                "/gui/api/connections/claude_cli/check", headers=world.headers, json={}).json()))
            asker.start()
            asker.join(0.3)
            assert asker.is_alive()                             # it waits for the measurement under way (the app is held)
            gate.set()
            asker.join(30)
            assert not asker.is_alive() and answer["row"]["installed"] is True
        assert len(world.detector.kwargs) == 1                                      # one measurement for everything
        assert world.detector.kwargs[0]["on_app_done"] is True
        assert world.detector.kwargs[0]["app_timeout_seconds"] == connections_module.APP_TIME_LIMIT_SECONDS
        assert world.detector.kwargs[0]["parallel_apps"] is True and "app" not in world.detector.kwargs[0]
    finally:
        world.services.runs.close()


def test_nothing_starts_by_itself_with_a_detector_that_a_test_put_in_or_without_the_person_s_yes(tmp_path):
    world = make_env(tmp_path)                                   # a replaced detector, the flag left alone
    try:
        with world.client:
            assert world.services.connections._flight is None
        assert world.detector.kwargs == []
        connections = world.services.connections
        connections._closing = False                             # the server above ended: this service is used again
        connections.background_check_on_start = True
        connections.require_discovery_consent = True             # the guard is on and nobody answered
        assert connections.start_background_check() is False
        connections.require_discovery_consent = None
        assert connections.start_background_check() is True
        assert wait_for(connections._flight.finished.is_set)
    finally:
        world.services.runs.close()


def test_the_page_checks_activations_and_options_asked_together_measure_the_apps_once(tmp_path):
    world = event_env(tmp_path, delays={"claude": 0.8, "codex": 0.2})
    try:
        _activate(world, "claude_cli")
        world.services.connections._last.clear()
        world.services.connections._detected_facts.clear()
        world.detector.kwargs.clear()
        with world.client:
            answers = {}

            def ask(name, call):
                answers[name] = call()

            calls = {"options": lambda: get(world, "/composer/options").status_code,
                     "activations": lambda: [row["state"] for row in world.services.executor_activations.status()
                                             if row["id"] == "claude_cli"],
                     **{identifier: (lambda identifier=identifier: world.client.post(
                         f"/gui/api/connections/{identifier}/check", headers=world.headers, json={}).status_code)
                        for identifier in APPS}}
            threads = [threading.Thread(target=ask, args=item) for item in calls.items()]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
        assert len(world.detector.kwargs) == 1, world.detector.kwargs
        assert answers["options"] == 200 and answers["activations"] == ["active"]
        assert all(answers[identifier] == 200 for identifier in APPS)
    finally:
        world.services.runs.close()


def test_an_explicit_check_after_the_automatic_one_measures_again(tmp_path, monkeypatch):
    world = event_env(tmp_path)
    try:
        connections = world.services.connections
        assert connections.start_background_check() is True
        connections._flight.finished.wait(10)
        within = connections.check("codex_cli")                      # a moment after the automatic row: that same row
        assert len(world.detector.kwargs) == 1 and within["installed"] is True
        monkeypatch.setattr(connections_module, "JOIN_GRACE_SECONDS", 0.0)
        connections.check("codex_cli")                               # «Check again» later: a new measurement of that app
        assert len(world.detector.kwargs) == 2 and world.detector.kwargs[1]["app"] == "codex"
    finally:
        world.services.runs.close()


def test_a_detector_that_does_not_tell_app_by_app_still_gives_every_row(tmp_path):
    world = make_env(tmp_path)                                       # CountingDetector: ``**kwargs`` that ignores the listener
    try:
        connections = world.services.connections
        connections.background_check_on_start = True
        assert connections.start_background_check() is True
        connections._flight.finished.wait(10)
        assert all(connections._last[identifier]["installed"] is True for identifier in APPS)
        assert len(world.detector.kwargs) == 1
    finally:
        world.services.runs.close()


def test_a_detector_with_a_fixed_signature_is_called_as_before(tmp_path):
    world = make_env(tmp_path)
    try:
        seen = []

        def old(*, cwd, context, include_antigravity, parallel_apps, include_requirements):
            seen.append(sorted(locals()))
            return FakeDetector()()

        world.services.connections.detector = old
        world.services.connections.list()
        assert len(seen) == 1
    finally:
        world.services.runs.close()


# --- the time limit in the rows -------------------------------------------------------------------------------------------------

def test_a_timed_out_app_reads_did_not_respond_and_the_other_rows_are_normal(tmp_path):
    world = event_env(tmp_path, timed_out={"claude"})
    try:
        connections = world.services.connections
        rows = {row["id"]: row for row in connections.list()["connections"]}
        assert rows["claude_cli"]["reason"] == "detection_timed_out" and rows["claude_cli"]["detection_timed_out"] is True
        assert rows["claude_cli"]["available"] is False and rows["claude_cli"]["installed"] is None
        assert "detection_timed_out" not in rows["codex_cli"] and rows["codex_cli"]["installed"] is True
        assert "claude" not in connections._detected_facts            # a fact of a slow app is never kept for a fingerprint
        assert "codex" in connections._detected_facts
        assert world.detector.kwargs[0]["app_timeout_seconds"] == connections_module.APP_TIME_LIMIT_SECONDS
    finally:
        world.services.runs.close()


def test_a_slow_app_never_pauses_an_active_executor_and_the_activation_never_measures_again(tmp_path):
    world = event_env(tmp_path)
    try:
        _activate(world, "claude_cli")
        connections = world.services.connections
        activations = world.services.executor_activations
        assert "claude" in connections._known_facts                   # the activation measured it for real
        connections._last.clear()
        connections._detected_facts.clear()
        world.detector.timed_out = {"claude"}                         # the machine is slow now: claude is cut off
        world.detector.kwargs.clear()
        assert connections.start_background_check() is True
        assert wait_for(connections._flight.finished.is_set)
        assert "claude" not in connections._detected_facts            # a cut-off app is never kept as a fact
        assert len(world.detector.kwargs) == 1
        states = {row["id"]: row["state"] for row in activations.status()}
        assert states["claude_cli"] == "active" and activations._read()["claude_cli"]["paused"] is None
        assert len(world.detector.kwargs) == 1                        # the status took the measurement: nothing measured again
        # a process that knows nothing of the app (it just started): the activation's own file and version stand in for it
        connections._known_facts.clear()
        connections._last.clear()
        connections._detected_facts.clear()
        assert connections.start_background_check() is True
        assert wait_for(connections._flight.finished.is_set)
        assert len(world.detector.kwargs) == 2
        states = {row["id"]: row["state"] for row in activations.status()}
        assert states["claude_cli"] == "active" and activations._read()["claude_cli"]["paused"] is None
        assert len(world.detector.kwargs) == 2
        # the substitution does not blind it: a real change of the app, measured in time, still pauses it
        world.detector.timed_out = set()
        world.detector.set("claude", version="9.0.0")
        connections._last.clear()
        connections._detected_facts.clear()
        assert connections.start_background_check() is True
        assert wait_for(connections._flight.finished.is_set)
        assert {row["id"]: row["state"] for row in activations.status()}["claude_cli"] == "paused"
    finally:
        world.services.runs.close()


def test_the_activation_measuring_by_itself_has_the_time_limit_and_a_slow_app_keeps_what_was_known(tmp_path):
    world = event_env(tmp_path)
    try:
        connections = world.services.connections
        assert connections.start_background_check() is True
        assert wait_for(connections._flight.finished.is_set)
        connections._flight.finished_at -= connections_module.SHARED_REPORT_SECONDS + 1     # that measurement is too old to reuse
        own = EventDetector(timed_out={"claude"})
        report = connections.shared_detector(own)(cwd=tmp_path, context="packaged_process", include_antigravity=True,
                                                  parallel_apps=True, include_requirements=False)
        assert own.calls == 1 and own.kwargs[0]["app_timeout_seconds"] == connections_module.APP_TIME_LIMIT_SECONDS
        facts = {fact["app"]: fact for fact in report["contexts"]["packaged_process"]["apps"]}
        assert facts["claude"]["detection"] == "detected" and facts["claude"]["version"] == "2.1.0"     # what was known
        assert facts["claude"]["session"] == {"state": "unknown"} and facts["codex"]["detection"] == "detected"
        # an app nothing is known of stays as measured (timed out): nothing to keep
        connections._known_facts.clear()
        again = connections.shared_detector(EventDetector(timed_out={"claude"}))(
            cwd=tmp_path, context="packaged_process", include_antigravity=True, parallel_apps=True, include_requirements=False)
        assert {fact["app"]: fact for fact in again["contexts"]["packaged_process"]["apps"]}["claude"]["detection"] == "timed_out"
        assert connections._shareable({"contexts": {"packaged_process": {"apps": [timed_out_fact("claude")]}}}) is True
        assert connections._shareable({"contexts": {"packaged_process": {"apps": []}}}) is False
    finally:
        world.services.runs.close()


def test_a_cold_slow_app_changes_no_fingerprint_and_no_activation_file(tmp_path):
    world = event_env(tmp_path)
    try:
        _activate(world, "codex_cli")                                 # one active executor; claude is not activated
        connections = world.services.connections
        activations = world.services.executor_activations
        file = Path(world.services.settings.local_dir) / "executors-activados.json"
        assert file.exists()
        before_file, before_print = file.read_bytes(), activations.fingerprint("codex_cli")
        connections._known_facts.clear()                              # cold: this process knows nothing of any app
        connections._last.clear()
        connections._detected_facts.clear()
        world.detector.timed_out = {"claude"}
        assert connections.start_background_check() is True
        assert wait_for(connections._flight.finished.is_set)
        calls = len(world.detector.kwargs)
        states = {row["id"]: row["state"] for row in activations.status()}
        assert states["codex_cli"] == "active" and states["claude_cli"] != "active"
        assert len(world.detector.kwargs) == calls                     # nothing measured again
        assert file.read_bytes() == before_file                        # the activation file is not written
        assert activations.fingerprint("codex_cli") == before_print    # no fingerprint changed
        assert list(file.parent.glob(file.name + ".*.tmp")) == []
        assert "claude_cli" not in activations._read()
    finally:
        world.services.runs.close()


def test_consent_given_later_and_a_check_asked_at_the_same_time_measure_the_apps_once(tmp_path):
    gate = threading.Event()
    world = event_env(tmp_path, gates={"claude": gate})
    try:
        connections = world.services.connections
        connections.require_discovery_consent = True                  # the guard is on and nobody answered at the start
        assert connections.start_background_check() is False
        results = {}
        workers = [threading.Thread(target=lambda: results.update(answer=connections.set_discovery("accepted"))),
                   threading.Thread(target=lambda: results.update(check=connections.check("claude_cli")))]
        # CI-T10: the check is asked while the measurement of the answer runs (the gate holds it). A check that falls between
        # the saved yes and its new generation measures its app under the old one, and the answer rightly measures it again.
        workers[0].start()
        assert world.detector.entered.wait(15)                        # the one measurement started
        workers[1].start()
        assert not wait_for(lambda: len(world.detector.kwargs) > 1, 0.3)     # the check joins it and starts no other
        assert workers[1].is_alive()
        gate.set()
        for worker in workers:
            worker.join(30)
        assert not any(worker.is_alive() for worker in workers)
        assert len(world.detector.kwargs) == 1, world.detector.kwargs
        assert connections._last["claude_cli"]["installed"] is True
        assert all(row["installed"] is True for row in results["answer"]["connections"] if row["id"] in APPS)
    finally:
        gate.set()
        world.services.runs.close()


def _consent_world(tmp_path, **detector_options):
    world = event_env(tmp_path, **detector_options)
    connections = world.services.connections
    connections.require_discovery_consent = True
    world.services.gui_settings.set_app_discovery("accepted", actor="user:gui", channel="gui")
    return world, connections


def _saved_app_rows(world):
    path = Path(world.services.settings.local_dir) / connections_module.LAST_RESULT_FILE
    if not path.exists():
        return []
    return [row["id"] for row in json.loads(path.read_text(encoding="utf-8"))["rows"] if row["id"] in APPS]


def test_a_check_that_passed_the_guard_cannot_write_its_row_back_after_the_yes_is_withdrawn(tmp_path):
    gate = threading.Event()
    world, connections = _consent_world(tmp_path, gates={"claude": gate})
    try:
        connections.background_check_on_start = False                 # a single check, not the measurement of all
        answer = {}
        worker = threading.Thread(target=lambda: answer.update(row=connections.check("claude_cli")))
        worker.start()
        assert world.detector.entered.wait(15)                        # it passed the guard and is measuring
        connections.set_discovery("declined")                         # the person withdraws now
        gate.set()
        worker.join(30)
        assert not worker.is_alive()
        assert answer["row"]["discovery"] == connections_module.CONSENT_REQUIRED and answer["row"].get("installed") is None
        assert connections._last["claude_cli"].get("discovery") == connections_module.CONSENT_REQUIRED
        assert _saved_app_rows(world) == []                           # nothing of an app in the saved file
        shown = {row["id"]: row for row in connections.snapshot()["connections"]}
        assert not any(shown[identifier].get("installed") for identifier in APPS)
        assert not any(row.get("saved") for identifier, row in shown.items() if identifier in APPS)
    finally:
        gate.set()
        world.services.runs.close()


def test_a_measurement_under_way_when_the_yes_is_withdrawn_is_dropped_whole(tmp_path):
    gate = threading.Event()
    world, connections = _consent_world(tmp_path, gates={"claude": gate})
    try:
        assert connections.start_background_check() is True
        flight = connections._flight
        assert wait_for(lambda: world.detector.announced["codex"].is_set())      # some apps are done, claude is held
        connections.set_discovery("declined")
        gate.set()
        assert wait_for(flight.finished.is_set)
        assert all(connections._last[identifier].get("discovery") == connections_module.CONSENT_REQUIRED for identifier in APPS)
        assert _saved_app_rows(world) == []
        shown = {row["id"]: row for row in connections.snapshot()["connections"]}
        assert not any(shown[identifier].get("installed") for identifier in APPS)
        assert connections._join_flight("claude_cli") is None         # nobody joins a measurement of an older answer
    finally:
        gate.set()
        world.services.runs.close()


def test_a_snapshot_never_shows_a_measured_app_row_when_the_yes_is_not_there(tmp_path):
    world, connections = _consent_world(tmp_path)
    try:
        connections.list()
        assert all(row["measured"] and row["installed"] for row in connections.snapshot()["connections"] if row["id"] in APPS)
        world.services.gui_settings.set_app_discovery("declined", actor="user:gui", channel="gui")   # withdrawn behind its back
        shown = {row["id"]: row for row in connections.snapshot()["connections"]}
        assert all(shown[identifier]["measured"] is False for identifier in APPS)
    finally:
        world.services.runs.close()


def test_a_snapshot_reads_the_consent_once_and_every_branch_uses_that_value(tmp_path):
    world, connections = _consent_world(tmp_path)
    try:
        connections.list()                                            # the saved file has the rows
        for first in (True, False):                                   # the yes is withdrawn (or not) right after the first read
            fresh = ConnectionServices(world.services, detector=world.detector, require_discovery_consent=True)
            reads = []

            def once(detector=None, first=first, reads=reads):
                reads.append(1)
                return first if len(reads) == 1 else not first        # a second read would disagree with the first

            fresh.discovery_allowed = once
            shown = fresh.snapshot()["connections"]
            assert len(reads) == 1                                    # one read for the whole snapshot
            apps = [row for row in shown if row["id"] in APPS]
            assert all(row.get("saved") is True for row in apps) is first
            assert (not any(row.get("saved") or row.get("installed") for row in apps)) is (not first)
    finally:
        world.services.runs.close()


def test_retry_measures_again_right_after_a_timeout_and_joins_a_measurement_still_running(tmp_path):
    gate = threading.Event()
    world = event_env(tmp_path, timed_out={"claude"}, gates={"agy": gate})
    try:
        connections = world.services.connections
        assert connections.start_background_check() is True
        flight = connections._flight
        assert wait_for(flight.events["claude_cli"].is_set)           # the row of claude is in
        answer = {}
        joined = threading.Thread(target=lambda: answer.update(row=connections.check("claude_cli", retry=True)))
        joined.start()                                                # claude answered, but the measurement is not over
        assert wait_for(lambda: len(world.detector.kwargs) == 2)      # it measured again by itself (its call is held by the gate too)
        gate.set()
        joined.join(30)
        assert answer["row"]["detection_timed_out"] is True
        assert len(world.detector.kwargs) == 2 and world.detector.kwargs[1]["app"] == "claude"      # an app that answered is measured again
        gate.set()
        assert wait_for(flight.finished.is_set)
        world.detector.timed_out = set()
        world.detector.kwargs.clear()
        assert connections.check("claude_cli")["detection_timed_out"] is True    # the plain check takes the row of that flight
        assert world.detector.kwargs == []
        row = connections.check("claude_cli", retry=True)             # Retry right after the timeout: one new measurement
        assert len(world.detector.kwargs) == 1 and world.detector.kwargs[0]["app"] == "claude"
        assert row["installed"] is True and "detection_timed_out" not in row
        answered = world.client.post("/gui/api/connections/claude_cli/check?retry=1", headers=world.headers, json={})
        assert answered.status_code == 200 and len(world.detector.kwargs) == 2
    finally:
        gate.set()
        world.services.runs.close()


def test_a_retry_joins_a_measurement_that_is_still_running_for_that_app(tmp_path):
    gate = threading.Event()
    world = event_env(tmp_path, gates={"claude": gate})
    try:
        connections = world.services.connections
        assert connections.start_background_check() is True
        assert wait_for(lambda: world.detector.announced["codex"].is_set())
        answer = {}
        worker = threading.Thread(target=lambda: answer.update(row=connections.check("claude_cli", retry=True)))
        worker.start()
        worker.join(0.3)
        assert worker.is_alive()                                      # it waits for the measurement under way
        gate.set()
        worker.join(30)
        assert answer["row"]["installed"] is True and len(world.detector.kwargs) == 1
    finally:
        gate.set()
        world.services.runs.close()


def test_a_measurement_cannot_be_published_after_the_end_of_the_server_decided(tmp_path):
    world = event_env(tmp_path)
    try:
        connections = world.services.connections
        cancelled = threading.Thread(target=lambda: connections.cancel_background_check(5.0))
        real = connections.discovery_allowed
        seen = {}

        def hook(detector=None):                                      # called inside ``_begin_flight``, under its lock
            if "done" not in seen:
                seen["done"] = True
                cancelled.start()
                cancelled.join(0.3)
                seen["cancel_waited"] = cancelled.is_alive()          # the end of the server waits for the publishing step
            return real(detector)

        connections.discovery_allowed = hook
        flight, started = connections._begin_flight()
        assert seen["cancel_waited"] is True
        assert started is True and flight is not None                 # it was published before the end was decided
        cancelled.join(30)
        assert not cancelled.is_alive() and connections._closing is True
        assert wait_for(flight.finished.is_set)
        assert not any(row.get("installed") for row in connections._last.values())      # and its result is dropped
        assert connections._begin_flight() == (None, False)           # nothing is published afterwards
    finally:
        world.services.runs.close()


def test_the_end_of_the_server_is_bounded_even_while_the_result_is_being_written_slowly(tmp_path):
    world = event_env(tmp_path)
    release = threading.Event()
    entered = threading.Event()
    try:
        connections = world.services.connections
        connections.background_check_on_start = False                 # a single check: the thread that saves is this one

        def slow(target, rows, sequence):
            entered.set()
            release.wait(30)

        connections._write_saved = slow
        worker = threading.Thread(target=lambda: connections.check("codex_cli"))
        worker.start()
        assert entered.wait(15)                                       # a result is being written, slowly, outside the lock
        started = time.monotonic()
        connections.cancel_background_check(0.2)
        assert time.monotonic() - started < 5 and worker.is_alive()   # the end did not wait for the writer
        assert connections.snapshot()["connections"]                  # nor does reading
        release.set()
        worker.join(30)
        assert not worker.is_alive()
    finally:
        release.set()
        world.services.runs.close()


def test_retry_of_an_app_whose_cut_off_probe_still_runs_starts_no_second_probe_until_it_ends(tmp_path):
    world = event_env(tmp_path, timed_out={"claude"})
    try:
        connections = world.services.connections
        assert connections.start_background_check() is True
        assert wait_for(connections._flight.finished.is_set)
        world.detector.timed_out = set()
        world.detector.lingering = {"claude"}                         # the old probe of claude is still running
        world.detector.kwargs.clear()
        answer = {}
        worker = threading.Thread(target=lambda: answer.update(row=connections.check("claude_cli", retry=True)))
        worker.start()
        worker.join(0.4)
        assert worker.is_alive() and world.detector.kwargs == []      # the row stays «Checking…»: nothing was started
        again = threading.Thread(target=lambda: connections.check("claude_cli", retry=True))
        again.start()
        again.join(0.2)
        assert again.is_alive() and world.detector.kwargs == []       # a second Retry piles nothing up either
        world.detector.lingering = set()                              # the old probe ended
        worker.join(30)
        again.join(30)
        assert not worker.is_alive() and not again.is_alive()
        assert answer["row"]["installed"] is True and 1 <= len(world.detector.kwargs) <= 2
        assert all(call["app"] == "claude" for call in world.detector.kwargs)
    finally:
        world.detector.lingering = set()
        world.services.runs.close()


def _all_gated(gate):
    return {app: gate for app in CANONICAL}


def test_the_answer_is_written_outside_the_lock_and_a_flight_of_the_window_is_dropped(tmp_path):
    gate = threading.Event()
    world, connections = _consent_world(tmp_path, gates=_all_gated(gate))
    entered = threading.Event()
    release = threading.Event()
    try:
        settings = world.services.gui_settings
        original = settings.set_app_discovery

        def slow(*args, **kwargs):                                    # the answer is being written: no lock is held
            entered.set()
            release.wait(30)
            return original(*args, **kwargs)

        settings.set_app_discovery = slow
        withdrawing = threading.Thread(target=lambda: connections.set_discovery("declined"))
        withdrawing.start()
        assert entered.wait(15)
        assert connections._state_lock.acquire(timeout=2)             # the end of the server needs this lock: it is free
        connections._state_lock.release()
        flight, started = connections._begin_flight()                 # the window: the old yes still stands, a flight starts
        assert started is True and world.detector.entered.wait(15)
        release.set()                                                 # the answer is written and published
        withdrawing.join(30)
        assert not withdrawing.is_alive()
        gate.set()
        assert wait_for(flight.finished.is_set)
        assert flight.generation != connections._generation           # ...and what it measured is dropped whole
        assert all(connections._last[identifier].get("discovery") == connections_module.CONSENT_REQUIRED for identifier in APPS)
        assert _saved_app_rows(world) == [] and connections._known_facts == {} and connections._detected_facts == {}
    finally:
        release.set()
        gate.set()
        world.services.runs.close()


def test_the_facts_of_a_measurement_are_dropped_when_the_consent_changed_while_it_ran(tmp_path):
    gate = threading.Event()
    world, connections = _consent_world(tmp_path, gates=_all_gated(gate))
    try:
        assert connections.start_background_check() is True
        flight = connections._flight
        assert world.detector.entered.wait(15)
        connections.set_discovery("declined")                         # withdrawn while every app is still being measured
        gate.set()
        assert wait_for(flight.finished.is_set)
        assert connections._known_facts == {} and connections._detected_facts == {}   # not remembered, not stored
        assert _saved_app_rows(world) == []
    finally:
        gate.set()
        world.services.runs.close()


def test_a_path_change_during_a_measurement_drops_its_result_and_nobody_joins_it(tmp_path):
    gate = threading.Event()
    world, connections = _consent_world(tmp_path, gates={"claude": gate})
    try:
        assert connections.start_background_check() is True
        flight = connections._flight
        assert world.detector.entered.wait(15) and wait_for(lambda: world.detector.announced["codex"].is_set())
        connections._after_change("claude_cli", "claude", connections_module.CLI_CLEARED_EVENT, None, "user:test")
        gate.set()                                                    # the old measurement ends under the old path
        assert wait_for(flight.finished.is_set)
        assert "claude_cli" not in connections._last                  # its row was not stored after the change
        assert connections._join_flight("claude_cli") is None         # and nobody joins it
        row = connections.check("claude_cli")
        assert row["installed"] is True and len(world.detector.kwargs) == 2     # the app is measured again, once
    finally:
        gate.set()
        world.services.runs.close()


class _WaitSignal(threading.Event):
    """An event that tells when somebody starts waiting on it (so a test changes the answer exactly during that wait)."""

    def __init__(self):
        super().__init__()
        self.waiting = threading.Event()

    def wait(self, timeout=None):
        self.waiting.set()
        return super().wait(timeout)


def test_a_check_that_joined_a_measurement_does_not_take_its_row_when_the_path_changed_during_the_wait(tmp_path):
    gate = threading.Event()
    world, connections = _consent_world(tmp_path, gates={"claude": gate})
    try:
        assert connections.start_background_check() is True
        flight = connections._flight
        signal = _WaitSignal()
        flight.events["claude_cli"] = signal
        assert world.detector.entered.wait(15)
        answer = {}
        worker = threading.Thread(target=lambda: answer.update(row=connections.check("claude_cli")))
        worker.start()
        assert signal.waiting.wait(15)                                # the check is joined and waiting for that app
        connections._after_change("claude_cli", "claude", connections_module.CLI_CLEARED_EVENT, None, "user:test")
        gate.set()
        worker.join(30)
        assert not worker.is_alive()
        # it did not take the row of the old path: the app was measured again, and that row is the one stored now
        assert connections._row_generation.get("claude_cli") == connections._generation
        assert len(world.detector.kwargs) >= 2
    finally:
        gate.set()
        world.services.runs.close()


def test_the_activation_gets_the_not_measured_report_when_the_answer_changed_while_it_measured(tmp_path):
    for action in ("withdraw", "path"):
        gate = threading.Event()
        world, connections = _consent_world(tmp_path / action, gates={"claude": gate})
        try:
            call = {"app": "claude", "cwd": Path.cwd(), "context": "packaged_process", "include_antigravity": True}
            answer = {}
            worker = threading.Thread(target=lambda: answer.update(report=connections.shared_detector(world.detector)(**call)))
            worker.start()
            assert world.detector.entered.wait(15)                    # the activation's own measurement is running
            if action == "withdraw":
                connections.set_discovery("declined")
            else:
                connections._after_change("claude_cli", "claude", connections_module.CLI_CLEARED_EVENT, None, "user:test")
            gate.set()
            worker.join(30)
            assert not worker.is_alive()
            fact = answer["report"]["contexts"]["packaged_process"]["apps"][0]
            assert fact["detection"] == "timed_out", action           # not the measured one: the activation keeps what it knew
        finally:
            gate.set()
            world.services.runs.close()


def test_the_activation_measuring_by_itself_goes_through_the_gate(tmp_path):
    world = event_env(tmp_path)
    try:
        connections = world.services.connections
        detector = connections.shared_detector(world.detector)
        call = {"app": "claude", "cwd": Path.cwd(), "context": "packaged_process", "include_antigravity": True}
        world.detector.lingering = {"claude"}                         # a cut-off probe of claude still runs
        answer = {}
        worker = threading.Thread(target=lambda: answer.update(report=detector(**call)))
        worker.start()
        worker.join(0.4)
        assert worker.is_alive() and world.detector.kwargs == []      # no probe in parallel with the old one
        world.detector.lingering = set()
        worker.join(30)
        assert not worker.is_alive() and len(world.detector.kwargs) == 1
    finally:
        world.detector.lingering = set()
        world.services.runs.close()
    world, connections = _consent_world(tmp_path / "withdrawn")
    try:
        connections.set_discovery("declined")
        before = len(world.detector.kwargs)
        report = connections.shared_detector(world.detector)(**call)
        assert len(world.detector.kwargs) == before                   # no yes: nothing is probed
        assert report["contexts"]["packaged_process"]["apps"][0]["detection"] == "timed_out"
    finally:
        world.services.runs.close()


def test_a_check_of_an_app_nobody_measured_starts_no_flight_while_its_old_probe_still_runs(tmp_path):
    world = event_env(tmp_path)
    try:
        connections = world.services.connections
        world.detector.lingering = {"claude"}                         # a cut-off probe of claude from before still runs
        answer = {}
        worker = threading.Thread(target=lambda: answer.update(row=connections.check("claude_cli")))
        worker.start()
        worker.join(0.4)
        assert worker.is_alive() and connections._flight is None      # no flight was published ahead of the probe check
        assert world.detector.kwargs == [] and not world.detector.entered.is_set()
        assert connections.start_background_check() is False         # the server start never waits and starts nothing either
        world.detector.lingering = set()                              # the old probe ended
        worker.join(30)
        assert not worker.is_alive() and answer["row"]["installed"] is True
        assert len(world.detector.kwargs) == 1                        # then exactly one measurement
    finally:
        world.detector.lingering = set()
        world.services.runs.close()


def _row_for_file(identifier, mark):
    return {"id": identifier, "kind": "executor", "checked_at": "2026-12-12T00:00:00+00:00", "mark": mark}


def test_an_older_result_never_replaces_a_newer_one_at_the_replace(tmp_path, monkeypatch):
    world = event_env(tmp_path)
    release = threading.Event()
    entered = threading.Event()
    try:
        connections = world.services.connections
        connections.background_check_on_start = False
        target = Path(world.services.settings.local_dir) / connections_module.LAST_RESULT_FILE
        real = connections_module.tempfile.mkstemp
        first = []

        def slow(*args, **kwargs):                                    # the OLDER writer is slow to serialize
            if not first:
                first.append(True)
                entered.set()
                release.wait(30)
            return real(*args, **kwargs)

        monkeypatch.setattr(connections_module.tempfile, "mkstemp", slow)
        older = threading.Thread(target=lambda: connections._write_saved(target, [_row_for_file("claude_cli", "old")], 100))
        older.start()
        assert entered.wait(15)
        connections._write_saved(target, [_row_for_file("claude_cli", "new")], 101)      # the newer one is written first
        release.set()
        older.join(30)
        assert not older.is_alive()
        assert json.loads(target.read_text(encoding="utf-8"))["rows"][0]["mark"] == "new"
        assert list(target.parent.glob(connections_module.LAST_RESULT_FILE + ".*.tmp")) == []
    finally:
        release.set()
        world.services.runs.close()


def test_the_end_of_the_server_waits_for_a_write_at_its_replace_and_no_write_lands_after_it(tmp_path, monkeypatch):
    world = event_env(tmp_path)
    release = threading.Event()
    entered = threading.Event()
    try:
        connections = world.services.connections
        connections.background_check_on_start = False
        target = Path(world.services.settings.local_dir) / connections_module.LAST_RESULT_FILE
        real = connections_module.os.replace

        def held(source, destination, *args, **kwargs):               # only the saved file's own replace is held
            if Path(destination) == target:
                entered.set()
                release.wait(30)
            return real(source, destination, *args, **kwargs)

        monkeypatch.setattr(connections_module.os, "replace", held)
        writer = threading.Thread(target=lambda: connections._write_saved(target, [_row_for_file("claude_cli", "a")], 200))
        writer.start()
        assert entered.wait(15)                                       # it passed the check and is at the replace
        ended = threading.Event()
        closing = threading.Thread(target=lambda: (connections.cancel_background_check(0.2), ended.set()))
        closing.start()
        assert wait_for(lambda: connections._closing)                 # the end was decided meanwhile
        assert not ended.wait(0.3)                                    # ...and it waits for that one replace (the barrier)
        release.set()
        writer.join(30)
        assert ended.wait(15)
        assert json.loads(target.read_text(encoding="utf-8"))["rows"][0]["mark"] == "a"     # it landed BEFORE the end finished
        connections._write_saved(target, [_row_for_file("claude_cli", "b")], 201)          # nothing lands after it
        assert json.loads(target.read_text(encoding="utf-8"))["rows"][0]["mark"] == "a"
        assert list(target.parent.glob(connections_module.LAST_RESULT_FILE + ".*.tmp")) == []
    finally:
        release.set()
        world.services.runs.close()


def test_a_stuck_read_of_the_saved_file_never_holds_the_end_of_the_server(tmp_path):
    world = event_env(tmp_path)
    release = threading.Event()
    entered = threading.Event()
    try:
        world.services.connections.list()                             # a saved file exists
        file = Path(world.services.settings.local_dir) / connections_module.LAST_RESULT_FILE
        before = file.read_bytes()
        fresh = ConnectionServices(world.services, detector=world.detector)
        original = fresh._load_saved_file

        def stuck():
            entered.set()
            release.wait(30)
            return original()

        fresh._load_saved_file = stuck
        worker = threading.Thread(target=fresh._save_last)
        worker.start()
        assert entered.wait(15)                                       # the save is reading the file, outside every lock
        started = time.monotonic()
        fresh.cancel_background_check(0.2)
        assert time.monotonic() - started < 5 and worker.is_alive()
        release.set()
        worker.join(30)
        assert not worker.is_alive() and file.read_bytes() == before  # nothing was written after the end
    finally:
        release.set()
        world.services.runs.close()


def test_a_write_waiting_when_the_server_ends_does_not_replace_the_file(tmp_path, monkeypatch):
    world = event_env(tmp_path)
    release = threading.Event()
    entered = threading.Event()
    try:
        connections = world.services.connections
        connections.background_check_on_start = False
        connections.list()
        file = Path(world.services.settings.local_dir) / connections_module.LAST_RESULT_FILE
        before = file.read_bytes()
        real = connections_module.tempfile.mkstemp

        def slow(*args, **kwargs):                                    # the write is slow to begin (under the write lock)
            entered.set()
            release.wait(30)
            return real(*args, **kwargs)

        monkeypatch.setattr(connections_module.tempfile, "mkstemp", slow)
        worker = threading.Thread(target=lambda: connections.check("codex_cli"))
        worker.start()
        assert entered.wait(15)
        started = time.monotonic()
        connections.cancel_background_check(0.2)
        assert time.monotonic() - started < 5                         # the end did not wait for the writer
        release.set()
        worker.join(30)
        assert not worker.is_alive()
        assert file.read_bytes() == before                            # the late write found «closing» and left the file alone
        assert list(file.parent.glob(connections_module.LAST_RESULT_FILE + ".*.tmp")) == []
    finally:
        release.set()
        world.services.runs.close()


def test_list_waits_for_a_measurement_and_measures_outside_its_own_lock(tmp_path):
    for flights in (True, False):
        gate = threading.Event()
        world = event_env(tmp_path / str(flights), gates={"claude": gate})
        try:
            connections = world.services.connections
            connections.background_check_on_start = flights
            worker = threading.Thread(target=connections.list)
            worker.start()
            assert world.detector.entered.wait(15) if not flights else wait_for(lambda: connections._flight is not None)
            assert connections._state_lock.acquire(timeout=2)          # a waiting or measuring list holds no state lock
            connections._state_lock.release()
            gate.set()
            worker.join(30)
            assert not worker.is_alive() and len(world.detector.kwargs) == 1
        finally:
            gate.set()
            world.services.runs.close()


def test_the_end_of_the_server_cancels_the_measurement_and_waits_for_it_a_second_at_most(tmp_path):
    gate = threading.Event()
    world = event_env(tmp_path, gates={"claude": gate})
    try:
        connections = world.services.connections
        assert connections.start_background_check() is True
        flight = connections._flight
        assert world.detector.entered.wait(15)
        started = time.monotonic()
        connections.cancel_background_check(0.2)                      # the app is held: the wait ends at the bound
        assert time.monotonic() - started < 5 and not flight.finished.is_set()
        assert connections.start_background_check() is False          # nothing new starts
        gate.set()
        assert wait_for(flight.finished.is_set)
        assert "claude_cli" not in connections._last                  # the result of a cancelled measurement is dropped
        assert "claude_cli" not in _saved_app_rows(world)
    finally:
        gate.set()
        world.services.runs.close()


def test_the_server_ends_without_waiting_for_a_held_measurement(tmp_path):
    gate = threading.Event()
    world = event_env(tmp_path, gates={"claude": gate})
    try:
        started = time.monotonic()
        with world.client:
            assert world.detector.entered.wait(15)
        assert time.monotonic() - started < 10                         # leaving the server waited about a second, not 30 s
        assert world.services.connections._closing is True
    finally:
        gate.set()
        world.services.runs.close()




def test_the_activation_takes_the_measurement_made_at_start_only_with_the_same_chosen_files(tmp_path):
    world = event_env(tmp_path)
    try:
        connections = world.services.connections
        original = FakeDetector()
        shared = connections.shared_detector(original)
        assert connections.start_background_check() is True
        connections._flight.finished.wait(10)
        before = len(world.detector.kwargs)
        report = shared(cwd=tmp_path, context="packaged_process", include_antigravity=True, parallel_apps=True,
                        include_requirements=False)
        assert original.calls == 0 and len(world.detector.kwargs) == before
        assert {fact["app"] for fact in report["contexts"]["packaged_process"]["apps"]} == set(CANONICAL)
        assert report is not connections._flight.report              # a copy: the caller may change it
        shared(cwd=tmp_path, context="packaged_process", include_antigravity=True, parallel_apps=True,
               include_requirements=False, configured_paths={"claude": "C:\\elsewhere\\claude.exe"})
        shared(cwd=tmp_path, context="packaged_process", include_antigravity=True, app="claude", include_requirements=False)
        assert original.calls == 2                                    # another file or one app: its own measurement
    finally:
        world.services.runs.close()


# --- the saved result -----------------------------------------------------------------------------------------------------------

def test_the_last_result_is_saved_without_raw_facts_and_drawn_at_once_with_its_own_age(tmp_path):
    world = event_env(tmp_path)
    try:
        world.services.connections.list()
        saved = Path(world.services.settings.local_dir) / connections_module.LAST_RESULT_FILE
        text = saved.read_text(encoding="utf-8")
        payload = json.loads(text)
        assert payload["schema"] == connections_module.LAST_RESULT_SCHEMA and len(payload["rows"]) == 8
        assert "person@example.test" not in text and "C:\\\\fake" not in text and "fake\\\\bin" not in text   # no account, no path
        # a later start: a new service has measured nothing, and the snapshot already has the rows with their time
        fresh = ConnectionServices(world.services, detector=world.detector)
        rows = {row["id"]: row for row in fresh.snapshot()["connections"]}
        assert all(row["measured"] is True and row["saved"] is True for row in rows.values())
        assert rows["claude_cli"]["checked_at"] == payload["rows"][[row["id"] for row in payload["rows"]].index("claude_cli")]["checked_at"]
        assert rows["claude_cli"]["installed"] is True
        replaced = fresh.check("claude_cli")                          # the new measurement replaces it
        assert "saved" not in replaced
        again = {row["id"]: row for row in fresh.snapshot()["connections"]}
        assert "saved" not in again["claude_cli"] and again["codex_cli"]["saved"] is True
        assert fresh.fresh_snapshot() is None                         # a saved row never counts as a recent measurement
    finally:
        world.services.runs.close()


def test_a_saved_app_row_is_not_shown_without_the_search_yes_and_a_broken_file_reads_as_none(tmp_path):
    world = event_env(tmp_path)
    try:
        world.services.connections.list()
        guarded = ConnectionServices(world.services, detector=world.detector, require_discovery_consent=True)
        assert [row["id"] for row in guarded.snapshot()["connections"] if row.get("saved")] == ["gemini", "openai", "ollama", "codex_acp"]
        world.services.gui_settings.set_app_discovery("accepted", actor="user:gui", channel="gui")
        accepted = ConnectionServices(world.services, detector=world.detector, require_discovery_consent=True)
        assert all(row.get("saved") for row in accepted.snapshot()["connections"])
        accepted.set_discovery("declined")                            # withdrawn: the saved app rows go too
        assert not any(row.get("saved") and row["id"] in APPS for row in accepted.snapshot()["connections"])
        file = Path(world.services.settings.local_dir) / connections_module.LAST_RESULT_FILE
        file.write_text("{not json", encoding="utf-8")
        broken = ConnectionServices(world.services, detector=world.detector)
        assert not any(row.get("saved") for row in broken.snapshot()["connections"])
        file.write_text(json.dumps({"schema": "other/1", "rows": [{"id": "claude_cli", "checked_at": "x"}]}), encoding="utf-8")
        assert not any(row.get("saved") for row in ConnectionServices(world.services, detector=world.detector).snapshot()["connections"])
    finally:
        world.services.runs.close()


# --- the page (node) ------------------------------------------------------------------------------------------------------------

def _node(script):
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", timeout=60, env={**os.environ, "TZ": "UTC"})
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


@needs_node
def test_a_saved_row_is_measured_again_whatever_its_age_and_says_how_old_it_is():
    out = _node(f"""
      Object.defineProperty(globalThis, 'navigator', {{value: {{language: 'en-US'}}, configurable: true}});
      const m = await import({json.dumps((APPS_JS / 'model.js').as_uri())});
      const opened = '2026-12-12T12:00:00Z';
      const payload = {{connections: [
        {{id: 'claude_cli', kind: 'executor', measured: true, saved: true, installed: true, available: true, checked_at: '2026-12-12T11:59:50Z'}},
        {{id: 'codex_cli', kind: 'executor', measured: true, installed: true, available: true, checked_at: '2026-12-12T11:59:50Z'}}]}};
      const view = m.buildAppsView(m.markRows(payload, ['claude_cli'], 'checking'), null, 'advanced', null, true);
      const now = Date.parse('2026-12-12T12:00:00Z');
      console.log(JSON.stringify({{ids: m.rowsToCheck(payload, opened),
        ages: [m.ageText('2026-12-12T11:59:50Z', now), m.ageText('2026-12-12T11:00:00Z', now), m.ageText('2026-12-10T12:00:00Z', now), m.ageText('bad', now)],
        chip: view.executors[0].chip}}));
    """)
    assert out["ids"] == ["claude_cli"]
    assert out["ages"] == ["1 min", "1 h", "2 d", ""]
    assert out["chip"]["status"] == "updating" and out["chip"]["label"].startswith("Checked ") and out["chip"]["label"].endswith("ago · checking…")


@needs_node
def test_a_timed_out_row_says_so_and_offers_retry():
    out = _node(f"""
      Object.defineProperty(globalThis, 'navigator', {{value: {{language: 'en-US'}}, configurable: true}});
      const m = await import({json.dumps((APPS_JS / 'model.js').as_uri())});
      const row = {{id: 'claude_cli', kind: 'executor', measured: true, installed: null, available: false,
        reason: 'detection_timed_out', detection_timed_out: true, checked_at: new Date().toISOString()}};
      const advanced = m.buildAppsView({{connections: [row]}}, null, 'advanced', null, true).executors[0];
      const simple = m.buildAppsView({{connections: [row]}}, null, 'simple', null, true).executors[0];
      console.log(JSON.stringify({{chip: advanced.chip, timedOut: advanced.timedOut, reason: advanced.reasonText, simple: simple.reasonText}}));
    """)
    assert out["chip"] == {"status": "timed_out", "label": "Did not respond in time"} and out["timedOut"] is True
    assert out["reason"] == "The app did not respond in time. Retry." and out["simple"] == "This app did not respond in time. Retry."


@needs_node
def test_a_timed_out_app_with_an_active_executor_never_says_sign_in_or_not_installed_in_either_mode():
    out = _node(f"""
      Object.defineProperty(globalThis, 'navigator', {{value: {{language: 'en-US'}}, configurable: true}});
      const m = await import({json.dumps((APPS_JS / 'model.js').as_uri())});
      const make = (installed) => ({{id: 'claude_cli', kind: 'executor', measured: true, installed, available: false,
        reason: 'detection_timed_out', detection_timed_out: true, version_result: 'timed_out', checked_at: new Date().toISOString()}});
      const out = {{}};
      for (const [name, state] of [['active', 'active'], ['paused', 'paused']]) {{
        for (const mode of ['simple', 'advanced']) for (const installed of [null, false]) {{
          const entry = m.buildAppsView({{connections: [make(installed)]}}, null, mode, {{executors: [{{id: 'claude_cli', state}}]}}, true).executors[0];
          out[name + '/' + mode + '/' + installed] = {{state: entry.simpleState, chip: entry.chip.label, step: entry.simpleStep,
            line: entry.missingLine, action: entry.action ? entry.action.kind : null,
            title: entry.action ? entry.action.title + ' ' + (entry.action.detail || '') : ''}};
        }}
      }}
      console.log(JSON.stringify(out));
    """)
    for key, entry in out.items():
        if key.startswith("active/"):
            assert entry["state"] == "Did not respond in time · Retry" and entry["chip"] == "Did not respond in time", key
            assert entry["step"] == "" and entry["action"] in (None, "info"), key       # at most the neutral «Retry» line
        else:                                   # a paused app stays paused: the timeout does not change what the person decided
            assert entry["state"] == "Paused", key
        assert not any(word in f"{entry['state']} {entry['chip']} {entry['line'] or ''} {entry['title']}".lower()
                       for word in ("sign in", "install")), key


@needs_node
def test_an_inactive_app_nothing_is_known_of_is_never_not_installed_or_sign_in_while_checked_or_after_the_time_limit():
    out = _node(f"""
      Object.defineProperty(globalThis, 'navigator', {{value: {{language: 'en-US'}}, configurable: true}});
      const m = await import({json.dumps((APPS_JS / 'model.js').as_uri())});
      const i18n = await import({json.dumps((JS / 'i18n.js').as_uri())});
      const activations = {{executors: [{{id: 'claude_cli', state: 'not_installed'}}]}};   // what the server says of a cut-off app
      const blank = {{connections: [{{id: 'claude_cli', kind: 'executor', measured: false}}]}};
      const timedOut = {{id: 'claude_cli', kind: 'executor', measured: true, installed: null, available: false,
        reason: 'detection_timed_out', detection_timed_out: true, version_result: 'timed_out', checked_at: new Date().toISOString()}};
      const out = {{}};
      for (const language of ['en', 'es']) {{
        i18n.setLanguage(language);
        const texts = {{checking: i18n.t('ext.apps.checking'), timedOut: i18n.t('ext.apps.state.timed_out'), chip: i18n.t('ext.apps.status.timed_out')}};
        for (const mode of ['simple', 'advanced']) {{
          const view = (payload) => m.buildAppsView(payload, null, mode, activations, true).executors[0];
          const pending = view(m.markRows(blank, ['claude_cli'], 'checking'));             // cold: no fact, the check runs
          const cold = view(blank);                                                         // cold, nobody asked yet
          const cut = view({{connections: [timedOut]}});                                    // after the time limit
          const retry = view(m.markRows({{connections: [timedOut]}}, ['claude_cli'], 'checking'));   // «Retry» pressed
          out[language + '/' + mode] = {{texts, pending: [pending.simpleState, pending.chip.label, pending.simpleStep],
            cold: [cold.simpleState, cold.chip.label], cut: [cut.simpleState, cut.chip.label, cut.simpleStep],
            retry: [retry.simpleState, retry.chip.label]}};
        }}
      }}
      console.log(JSON.stringify(out));
    """)
    assert set(out) == {"en/simple", "en/advanced", "es/simple", "es/advanced"}
    for key, entry in out.items():
        texts = entry["texts"]
        assert entry["pending"] == [texts["checking"], texts["checking"], ""], key         # «Checking…» while it runs
        assert entry["retry"] == [texts["checking"], texts["checking"]], key
        assert entry["cut"] == [texts["timedOut"], texts["chip"], ""], key                  # «Did not respond in time · Retry»
        shown = " ".join(str(item) for name in ("pending", "cold", "cut", "retry") for item in entry[name]).lower()
        assert not any(word in shown for word in ("install", "sign in", "iniciar sesi", "sesión", "ready", "lista")), (key, shown)


def test_the_new_texts_exist_in_english_and_spanish_and_the_page_only_adds_the_retry_label():
    source = (APPS_JS / "i18n.js").read_text(encoding="utf-8")
    keys = ("ext.apps.updating_age", "ext.apps.age.minutes", "ext.apps.age.hours", "ext.apps.age.days", "ext.apps.retry",
            "ext.apps.status.timed_out", "ext.apps.chip.timed_out", "ext.apps.reason.detection_timed_out", "ext.apps.reason_simple.detection_timed_out",
            "ext.apps.state.timed_out")
    assert all(source.count(f'"{key}":') == 2 for key in keys)
    index = (APPS_JS / "index.js").read_text(encoding="utf-8")
    assert 'item.timedOut ? t("ext.apps.retry")' in index


@needs_node
def test_each_card_changes_by_itself_when_its_own_check_ends():
    script = DOM_PRELUDE + f"""
      const {{ setCurrentMode }} = await import({json.dumps((JS / 'gui-mode.js').as_uri())});
      const {{ setLanguage }} = await import({json.dumps((JS / 'i18n.js').as_uri())});
      const {{ AppsView }} = await import({json.dumps((APPS_JS / 'index.js').as_uri())});
      const {{ render, html }} = await import({json.dumps((STATIC_DIR / 'vendor' / 'htm-preact-standalone.module.js').as_uri())});
      setCurrentMode('advanced');
      setLanguage('en');
      const ids = ['claude_cli', 'codex_cli'];
      const release = {{}};
      const saved = {{id: 'claude_cli', kind: 'executor', measured: true, saved: true, installed: true, available: true,
        version: '1.0.0', checked_at: new Date(Date.now() - 2 * 3600 * 1000).toISOString()}};
      globalThis.fetch = async (path, options = {{}}) => {{
        const text = String(path);
        const check = ids.find((id) => text.includes('/connections/' + id + '/check'));
        if (check) return new Promise((resolve) => {{ release[check] = (row) => resolve({{ok: true, status: 200, json: async () => row}}); }});
        const payload = text.includes('/connections?cached=1')
          ? {{connections: [saved, {{id: 'codex_cli', kind: 'executor', measured: false}}]}}
          : text.includes('/executors/activations') ? {{executors: []}} : {{}};
        return {{ok: true, status: 200, json: async () => payload}};
      }};
      const root = document.createElement('div');
      render(html`<${{AppsView}} token="fake" />`, root);
      await waitUntil(() => Boolean(release.claude_cli && release.codex_cli), 5000, 'both checks');
      const cards = () => allElements(root).filter((node) => hasClass(node, 'apps-card'));
      await waitUntil(() => cards().length === 2, 5000, 'two cards');
      const text = (index) => cards()[index].textContent;
      const first = [text(0), text(1)];
      release.codex_cli({{id: 'codex_cli', kind: 'executor', measured: true, installed: false, available: false,
        reason: 'not_installed', checked_at: new Date().toISOString()}});
      await waitUntil(() => /Not installed\\./.test(text(1)), 5000, 'codex card');
      const middle = [text(0), text(1)];
      release.claude_cli({{id: 'claude_cli', kind: 'executor', measured: true, installed: null, available: false,
        reason: 'detection_timed_out', detection_timed_out: true, checked_at: new Date().toISOString()}});
      await waitUntil(() => /Did not respond in time/.test(text(0)), 5000, 'claude card');
      const retry = allElements(root).some((node) => node.localName === 'button' && node.textContent.trim() === 'Retry');
      console.log(JSON.stringify({{first, middle, retry, last: text(0)}}));
      render(null, root);
    """
    out = _node(script)
    assert "Checked 2 h ago · checking…" in out["first"][0] and "Checking" in out["first"][1]
    assert "Checked 2 h ago · checking…" in out["middle"][0]          # the slow card was not touched by the other one
    assert "Not installed." in out["middle"][1] and "Not installed." not in out["middle"][0]
    assert out["retry"] is True and "Did not respond in time" in out["last"]


def test_asset_server_has_capacity_for_parallel_browser_module_requests():
    assert _AssetServer.request_queue_size >= 64
    assert _AssetServer.daemon_threads is True


@needs_edge
def test_in_edge_an_app_card_changes_by_itself_without_reloading_the_page(tmp_path):
    import functools
    from edge_gate import EDGE_CLOSE_JS

    page = f"""<!doctype html><meta charset="utf-8"><title>t54b</title>
<link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/extensions/apps/style.css"><div id="root"></div>
<script type="module">
  import {{ setCurrentMode }} from "/js/gui-mode.js";
  import {{ setLanguage }} from "/js/i18n.js";
  import {{ AppsView }} from "/extensions/apps/index.js";
  import {{ render, html }} from "/vendor/htm-preact-standalone.module.js";
  setCurrentMode("advanced"); setLanguage("en");
  window.release = {{}};
  window.fetch = async (path) => {{
    const text = String(path);
    const id = ["claude_cli", "codex_cli"].find((name) => text.includes("/connections/" + name + "/check"));
    if (id) return new Promise((resolve) => {{ window.release[id] = (row) => resolve({{ ok: true, status: 200, json: async () => row }}); }});
    const payload = text.includes("/connections?cached=1")
      ? {{ connections: [{{ id: "claude_cli", kind: "executor", measured: false }}, {{ id: "codex_cli", kind: "executor", measured: false }}] }}
      : text.includes("/executors/activations") ? {{ executors: [] }} : {{}};
    return {{ ok: true, status: 200, json: async () => payload }};
  }};
  window.loadedAt = performance.timeOrigin;
  render(html`<${{AppsView}} token="fake" />`, document.getElementById("root"));
</script>"""
    (tmp_path / "t54b.html").write_text(page, encoding="utf-8")

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"   # one connection for many files, as in CI-T16: with one per file Edge can lose one

        def guess_type(self, path):      # a browser refuses a module served as text/plain (the Windows registry may say so)
            return {".js": "text/javascript", ".css": "text/css", ".html": "text/html"}.get(Path(str(path)).suffix.lower()) \
                or super().guess_type(path)

        def do_GET(self):
            if self.path == "/t54b.html":
                body = (tmp_path / "t54b.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            super().do_GET()

        def log_message(self, *args):
            pass

    server = _AssetServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(STATIC_DIR)))
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    script = EDGE_CLOSE_JS + r"""
      import { spawn } from "node:child_process";
      import { createServer } from "node:net";
      const [url, edge, profile] = process.argv.slice(1);
      const port = await new Promise(resolve => {
        const probe = createServer();
        probe.listen(0, "127.0.0.1", () => { const value = probe.address().port; probe.close(() => resolve(value)); });
      });
      const browser = spawn(edge, ["--headless=new", "--disable-gpu", "--no-first-run",
        `--remote-debugging-port=${port}`, "--remote-debugging-address=127.0.0.1",
        `--user-data-dir=${profile}`, "about:blank"], {stdio: "ignore"});
      let ws;
      try {
        let ready;
        for (let i = 0; i < 150 && !ready; i++) {
          try { ready = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); }
          catch { await new Promise(resolve => setTimeout(resolve, 100)); }
        }
        if (!ready) throw new Error("Edge did not open its debugging port");
        const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, {method: "PUT"})).json();
        ws = new WebSocket(target.webSocketDebuggerUrl);
        await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
        let next = 0; const pending = new Map(); const problems = [];
        ws.onmessage = ({data}) => {
          const m = JSON.parse(data);
          if (pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
          else if (m.method === "Runtime.exceptionThrown") problems.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
          else if (m.method === "Log.entryAdded" && m.params.entry.level === "error") problems.push(m.params.entry.text + " " + (m.params.entry.url || ""));
        };
        const send = (method, params = {}) => new Promise(resolve => { const id = ++next; pending.set(id, resolve);
          ws.send(JSON.stringify({id, method, params})); }).then(m => { if (m.error) throw new Error(method + ": " + m.error.message); return m.result; });
        const evaluate = async expression => (await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true})).result.value;
        await send("Page.enable"); await send("Runtime.enable"); await send("Log.enable");
        await send("Page.navigate", {url});
        const until = async (expression, label) => {
          const deadline = Date.now() + 30000;              // a deadline, not a count: a loaded machine is slower
          while (Date.now() < deadline) {
            if (await evaluate(expression)) return;
            await new Promise(resolve => setTimeout(resolve, 50));
          }
          throw new Error("timeout waiting for " + label + ": " + await evaluate("document.getElementById('root').innerHTML.slice(0, 700)") + " | page problems: " + problems.join(" ; "));
        };
        await until(`Boolean(window.release && window.release.claude_cli && window.release.codex_cli)`, "both checks asked");
        const cards = `[...document.querySelectorAll(".apps-card")].map(card => card.textContent)`;
        const origin = await evaluate("window.loadedAt");
        const first = await evaluate(cards);
        await evaluate(`window.release.codex_cli({id: "codex_cli", kind: "executor", measured: true, installed: false, available: false, reason: "not_installed", checked_at: new Date().toISOString()}), 1`);
        await until(`(${cards}).length === 2 && /Not installed\./.test((${cards})[1])`, "codex card");
        const middle = await evaluate(cards);
        await evaluate(`window.release.claude_cli({id: "claude_cli", kind: "executor", measured: true, installed: null, available: false, reason: "detection_timed_out", detection_timed_out: true, checked_at: new Date().toISOString()}), 1`);
        await until(`/Did not respond in time/.test((${cards})[0])`, "claude card");
        console.log(JSON.stringify({first, middle, last: await evaluate(cards), sameLoad: origin === await evaluate("window.loadedAt")}));
      } finally { ws?.close(); await closeEdge(browser, port); }
    """
    try:
        done = subprocess.run([NODE, "--input-type=module", "-e", script, f"http://127.0.0.1:{server.server_address[1]}/t54b.html",
                               str(EDGE), str(tmp_path / "edge-profile")], capture_output=True, text=True, encoding="utf-8",
                              timeout=150, env=os.environ.copy())
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join()
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert all("Checking" in card for card in result["first"])
    assert "Not installed." in result["middle"][1] and "Not installed." not in result["middle"][0]   # only the finished app changed
    assert "Did not respond in time" in result["last"][0] and result["sameLoad"] is True
