# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Durable worker claims, leases and in-process concurrency."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from multiagent.cli import build_parser
from multiagent.config import Settings
from multiagent.contracts import RunStatus, SocialPostRequest
from multiagent.db.database import Database
from multiagent.db.store import Store
from multiagent.worker import LocalWorker


NOW = "2026-11-18T15:00:00+00:00"
LATER = "2026-11-18T15:01:00+00:00"


def stores(tmp_path):
    settings = Settings(data_dir=tmp_path, db_path=tmp_path / "runs.sqlite", worker_enabled=False)
    first = Store(Database(settings))
    first.db.migrate()
    return first, Store(Database(settings))


def queued(store, project="one"):
    return store.create_run(
        SocialPostRequest(project_name=project, objective="Create content", topic="worker test"),
        max_llm_calls=4, max_run_seconds=300,
    )["id"]


class BlockingEngine:
    def __init__(self, store, *, expected=1):
        self.store = store
        self.expected = expected
        self.started = threading.Event()
        self.release = threading.Event()
        self._lock = threading.Lock()
        self.calls = []

    def check_approval_deadlines(self):
        return 0

    def process_run(self, run_id):
        self.store.update_run(run_id, status=RunStatus.RUNNING.value)
        with self._lock:
            self.calls.append(run_id)
            if len(self.calls) >= self.expected:
                self.started.set()
        assert self.release.wait(10), "test did not release the engine"
        run = self.store.get_run(run_id)
        status = RunStatus.CANCELLED.value if run["cancel_requested"] else RunStatus.COMPLETED.value
        self.store.update_run(run_id, status=status)


def test_two_stores_claim_one_run_once(tmp_path):
    first, second = stores(tmp_path)
    run_id = queued(first)
    gate = threading.Barrier(2)

    def compete(store, owner):
        gate.wait()
        return store.claim_queued_run(owner, lease_seconds=30, now=NOW)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(compete, first, "first")
        b = pool.submit(compete, second, "second")
        winners = [result for result in (a.result(), b.result()) if result is not None]
    assert len(winners) == 1
    assert winners[0]["id"] == run_id
    assert first.get_run(run_id)["worker_id"] in {"first", "second"}


def test_two_workers_execute_a_run_only_once(tmp_path):
    first, second = stores(tmp_path)
    run_id = queued(first)
    left, right = BlockingEngine(first), BlockingEngine(second)
    workers = [LocalWorker(first, left, 0.06), LocalWorker(second, right, 0.06)]
    for worker in workers:
        worker.start()
    try:
        assert left.started.wait(5) or right.started.wait(5)
        assert left.calls + right.calls == [run_id]
        left.release.set()
        right.release.set()
        for worker in workers:
            worker.stop()
        assert first.get_run(run_id)["status"] == "completed"
    finally:
        left.release.set()
        right.release.set()
        for worker in workers:
            worker.stop()


def test_expired_run_recovers_but_live_run_survives(tmp_path):
    first, second = stores(tmp_path)
    dead, live = queued(first), queued(first)
    first.update_run(dead, status="running", worker_id="dead", heartbeat_at=NOW)
    first.update_run(live, status="running", worker_id="live", heartbeat_at=LATER)
    recovered = second.recover_running_runs("new", lease_seconds=30, now=LATER)
    assert recovered == [dead]
    assert second.get_run(dead)["status"] == "queued"
    assert second.get_run(live)["status"] == "running"
    assert second.get_run(live)["worker_id"] == "live"
    assert [e["event_type"] for e in second.get_run(dead)["events"]].count("run_interrupted") == 1
    assert not any(e["event_type"] == "run_interrupted" for e in second.get_run(live)["events"])


def test_active_worker_renews_lease_during_blocked_execution(tmp_path):
    first, second = stores(tmp_path)
    run_id = queued(first)
    clock = [NOW]
    renewed = threading.Event()
    original_renew = first.renew_lease

    def observe_renew(*args, **kwargs):
        result = original_renew(*args, **kwargs)
        if kwargs.get("now") == LATER:
            renewed.set()
        return result

    first.renew_lease = observe_renew
    engine = BlockingEngine(first)
    worker = LocalWorker(first, engine, 0.06, lease_seconds=30, clock=lambda: clock[0])
    worker.start()
    try:
        assert engine.started.wait(5)
        clock[0] = LATER
        assert renewed.wait(5)
        assert second.recover_running_runs("other", lease_seconds=30, now=LATER) == []
        assert second.get_run(run_id)["worker_id"] == worker.worker_id
    finally:
        engine.release.set()
        worker.stop()


def test_worker_never_recovers_its_own_live_run_within_one_pass(tmp_path):
    # Every clock reading is 31 s after the previous one, so a pass that renewed its lease with
    # one reading and recovered stale runs with a later one would requeue its own live run.
    first, _ = stores(tmp_path)
    run_id = queued(first)
    engine = BlockingEngine(first)
    lock = threading.Lock()
    readings = [0]
    after_start = [0]
    passes = threading.Event()

    def clock():
        with lock:
            readings[0] += 1
            if engine.started.is_set():
                after_start[0] += 1
                if after_start[0] >= 4:
                    passes.set()
            return (datetime.fromisoformat(NOW) + timedelta(seconds=31 * readings[0])).isoformat()

    worker = LocalWorker(first, engine, 0.02, lease_seconds=30, clock=clock)
    worker.start()
    try:
        assert engine.started.wait(5)
        assert passes.wait(5)
        run = first.get_run(run_id)
        assert run["worker_id"] == worker.worker_id
        assert run["status"] == RunStatus.RUNNING.value
        assert not any(e["event_type"] == "run_interrupted" for e in run["events"])
        assert engine.calls == [run_id]
    finally:
        engine.release.set()
        worker.stop()


def test_global_and_project_limits_use_shared_claim_transaction(tmp_path):
    first, second = stores(tmp_path)
    a, b, c = queued(first, "one"), queued(first, "one"), queued(first, "two")
    assert first.claim_queued_run("first", lease_seconds=30, max_active_total=1, now=NOW)["id"] == a
    assert second.claim_queued_run("second", lease_seconds=30, max_active_total=1, now=NOW) is None
    assert second.claim_queued_run(
        "second", lease_seconds=30, max_active_per_project=1, now=NOW,
    )["id"] == c
    assert first.claim_queued_run(
        "first", lease_seconds=30, max_active_per_project=1, now=NOW,
    ) is None
    assert first.get_run(b)["worker_id"] in ("", None)


def test_three_runs_execute_together_and_shutdown_waits(tmp_path):
    first, _ = stores(tmp_path)
    ids = {queued(first) for _ in range(3)}
    engine = BlockingEngine(first, expected=3)
    worker = LocalWorker(first, engine, 0.06, concurrency=3, lease_seconds=30,
                         shutdown_wait_seconds=3)
    worker.start()
    try:
        assert engine.started.wait(5)
        assert set(engine.calls) == ids
        done = threading.Event()
        stopper = threading.Thread(target=lambda: (worker.stop(), done.set()))
        stopper.start()
        assert worker._stop.wait(1)
        assert not done.is_set()
        engine.release.set()
        assert done.wait(5)
        stopper.join()
        assert all(first.get_run(run_id)["status"] == "completed" for run_id in ids)
    finally:
        engine.release.set()
        worker.stop()


def test_shutdown_timeout_leaves_lease_for_later_recovery(tmp_path):
    first, second = stores(tmp_path)
    run_id = queued(first)
    engine = BlockingEngine(first)
    worker = LocalWorker(first, engine, 0.06, shutdown_wait_seconds=0, clock=lambda: NOW)
    worker.start()
    try:
        assert engine.started.wait(5)
        worker.stop()
        assert worker._thread is not None and not worker._thread.is_alive()
        assert second.recover_running_runs("replacement", lease_seconds=30, now=LATER) == [run_id]
    finally:
        engine.release.set()
        for thread in worker._active.values():
            thread.join(5)


def test_cancel_one_of_multiple_active_runs(tmp_path):
    first, _ = stores(tmp_path)
    one, two = queued(first), queued(first)
    engine = BlockingEngine(first, expected=2)
    worker = LocalWorker(first, engine, 0.06, concurrency=2)
    worker.start()
    try:
        assert engine.started.wait(5)
        first.update_run(one, cancel_requested=1)
        engine.release.set()
        worker.stop()
        assert first.get_run(one)["status"] == "cancelled"
        assert first.get_run(two)["status"] == "completed"
    finally:
        engine.release.set()
        worker.stop()


def test_startup_does_not_take_live_run(tmp_path):
    first, second = stores(tmp_path)
    run_id = queued(first)
    first.update_run(run_id, status="running", worker_id="live", heartbeat_at=NOW)
    engine = BlockingEngine(second)
    worker = LocalWorker(second, engine, 0.06, clock=lambda: NOW)
    worker.start()
    try:
        assert second.get_run(run_id)["worker_id"] == "live"
        assert second.get_run(run_id)["status"] == "running"
        assert not engine.calls
    finally:
        engine.release.set()
        worker.stop()


def test_worker_cli_exposes_concurrency():
    args = build_parser().parse_args(["worker", "--concurrency", "3"])
    assert args.concurrency == 3


def test_worker_without_on_finished_does_what_it_did_and_a_hook_failure_changes_nothing(tmp_path):
    """ARR3-T03: no hook is the default; a hook runs after the claim is released and its failure is only logged."""
    store, _ = stores(tmp_path)
    first = queued(store)
    plain = LocalWorker(store, BlockingEngine(store), 0.06)
    assert plain.on_finished is None
    plain.engine.release.set()
    assert plain.process_once() and store.get_run(first)["status"] == "completed"

    seen = []

    def hook(run_id):
        seen.append((run_id, store.get_run(run_id)["status"]))
        raise RuntimeError("hook down")
    second = queued(store, project="two")
    hooked = LocalWorker(store, BlockingEngine(store), 0.06, on_finished=hook)
    hooked.engine.release.set()
    assert hooked.process_once()
    assert seen == [(second, "completed")] and store.get_run(second)["status"] == "completed"


# ORQ-T84: an expired lease is a suspicion, not a death; the clock of the PC can stop, jump or go back.

class PassesEngine(BlockingEngine):
    """Counts the periodic passes of its worker, which ask for the approval deadlines once each."""

    def __init__(self, store, *, passes):
        super().__init__(store)
        self.left = passes
        self.passed = threading.Event()
        self.release.set()

    def check_approval_deadlines(self):
        self.left -= 1
        if self.left <= 0:
            self.passed.set()
        return 0


def shifted(**delta):
    return lambda: (datetime.now(timezone.utc) + timedelta(**delta)).isoformat()


def interruptions(store, run_id):
    return [event for event in store.get_run(run_id)["events"] if event["event_type"] == "run_interrupted"]


@contextmanager
def live_process():
    """A process of this test that is alive and is not a worker: what a reused process id looks like."""
    process = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    try:
        yield process.pid
    finally:
        process.stdin.close()
        process.wait(30)


class Watching:
    """One worker that looks at the queue once per call, with a clock and a monotonic time this test moves."""

    def __init__(self, store, start, *, lease_seconds=30):
        self.wall, self.mono = datetime.fromisoformat(start), 1000.0
        self.engine = BlockingEngine(store)
        self.engine.release.set()
        self.worker = LocalWorker(store, self.engine, 1, lease_seconds=lease_seconds,
                                  clock=lambda: self.wall.isoformat(), monotonic=lambda: self.mono)

    def look(self, *, after=0.0, wall_after=None):
        self.mono += after
        self.wall += timedelta(seconds=after if wall_after is None else wall_after)
        return self.worker.process_once()


@pytest.mark.parametrize("jump", [timedelta(hours=1), timedelta(hours=-1)])
def test_a_clock_jump_does_not_run_a_live_job_twice(tmp_path, jump):
    first, second = stores(tmp_path)
    run_id = queued(first)
    left, right = BlockingEngine(first), PassesEngine(second, passes=5)
    owner = LocalWorker(first, left, 0.06)
    observer = LocalWorker(second, right, 0.06, clock=shifted(seconds=jump.total_seconds()))
    owner.start()
    try:
        assert left.started.wait(5)
        observer.start()
        assert right.passed.wait(10)
        run = second.get_run(run_id)
        assert (right.calls, run["status"], run["worker_id"]) == ([], "running", owner.worker_id)
        assert interruptions(second, run_id) == []
        left.release.set()
        owner.stop()
        observer.stop()
        assert left.calls + right.calls == [run_id]
        assert second.get_run(run_id)["status"] == "completed"
    finally:
        left.release.set()
        owner.stop()
        observer.stop()


def test_a_clock_jump_does_not_take_a_job_its_live_owner_claimed_and_has_not_started(tmp_path):
    first, second = stores(tmp_path)
    run_id = queued(first)
    owner = LocalWorker(first, BlockingEngine(first), 1)
    assert first.claim_queued_run(owner.worker_id, lease_seconds=30, now=NOW)["id"] == run_id
    observer = Watching(second, NOW)
    assert observer.look(after=1, wall_after=3600) is False
    assert observer.engine.calls == []
    assert second.get_run(run_id)["worker_id"] == owner.worker_id


@pytest.mark.parametrize("limit, other_project", [("max_active_total", "two"), ("max_active_per_project", "one")])
def test_a_clock_jump_does_not_open_a_place_over_the_limit_of_active_runs(tmp_path, limit, other_project):
    first, second = stores(tmp_path)
    running = queued(first, "one")
    owner = LocalWorker(first, BlockingEngine(first), 1)
    assert first.claim_queued_run(owner.worker_id, lease_seconds=30, now=NOW)["id"] == running
    first.update_run(running, status="running")
    queued(first, other_project)
    observer = Watching(second, NOW)
    setattr(observer.worker, limit, 1)
    assert observer.look(after=1, wall_after=3600) is False
    assert observer.engine.calls == []


def test_the_run_of_a_process_that_died_comes_back_at_the_first_look(tmp_path):
    first, second = stores(tmp_path)
    run_id = queued(first)
    script = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from multiagent.config import Settings\n"
        "from multiagent.db.database import Database\n"
        "from multiagent.db.store import Store\n"
        "from multiagent.worker import LocalWorker\n"
        "folder = Path(sys.argv[1])\n"
        "store = Store(Database(Settings(data_dir=folder, db_path=folder / 'runs.sqlite', worker_enabled=False)))\n"
        "class Dies:\n"
        "    def check_approval_deadlines(self): return 0\n"
        "    def process_run(self, run_id):\n"
        "        store.update_run(run_id, status='running')\n"
        "        os._exit(7)\n"
        "print(os.getpid(), flush=True)\n"                          # a venv on Windows starts Python through a stub
        "LocalWorker(store, Dies(), clock=lambda: sys.argv[2]).process_once()\n")
    child = subprocess.run([sys.executable, "-c", script, str(tmp_path), NOW], stdout=subprocess.PIPE, text=True, timeout=60)
    assert child.returncode == 7
    assert second.get_run(run_id)["worker_id"].startswith(f"{child.stdout.strip()}-")
    observer = Watching(second, NOW)
    assert observer.look(after=29) is False                        # its lease has not expired yet, as always
    assert observer.look(after=2) is True                          # expired and its process is gone: no extra wait
    assert observer.engine.calls == [run_id]
    assert interruptions(second, run_id)[0]["payload"]["reason"] == "backend_restart"


def test_a_previous_process_with_my_own_id_is_dead(tmp_path):
    # A container gives every start the same process id, so the id alone would call the dead owner alive.
    first, _ = stores(tmp_path)
    run_id = queued(first)
    first.update_run(run_id, status="running", worker_id=f"{os.getpid()}-0123abcd", heartbeat_at=NOW)
    observer = Watching(first, NOW)
    assert observer.look(after=31) is True
    assert observer.engine.calls == [run_id]


@pytest.mark.parametrize("jump", [0, 3600, -3600])
def test_a_reused_process_id_delays_the_recovery_by_one_lease_and_no_more(tmp_path, jump):
    first, _ = stores(tmp_path)
    run_id = queued(first)
    with live_process() as pid:
        first.update_run(run_id, status="running", worker_id=f"{pid}-0123abcd", heartbeat_at=NOW)
        observer = Watching(first, NOW)
        assert observer.look(after=31, wall_after=31 + jump) is False      # first sighting of the expired lease
        for second in range(1, 30):
            assert observer.look(after=1) is False, second
        assert observer.look(after=1) is True
    assert observer.engine.calls == [run_id]
    assert len(interruptions(first, run_id)) == 1


def test_a_night_asleep_does_not_count_as_watching(tmp_path):
    first, _ = stores(tmp_path)
    run_id = queued(first)
    with live_process() as pid:
        owner = f"{pid}-0123abcd"
        first.update_run(run_id, status="running", worker_id=owner, heartbeat_at=NOW)
        observer = Watching(first, NOW)
        assert observer.look(after=31) is False                            # the lease looks expired: one sighting
        assert observer.look(after=8 * 3600) is False                      # both programs slept; mine woke up first
        assert observer.look(after=1) is False
        assert first.renew_lease(run_id, owner, now=observer.wall.isoformat())
        for _ in range(40):                                                # the owner is back and renews every 10 s
            assert observer.look(after=1) is False
            if observer.mono % 10 == 0:
                first.renew_lease(run_id, owner, now=observer.wall.isoformat())
    assert observer.engine.calls == []
    assert first.get_run(run_id)["worker_id"] == owner


def test_a_clock_that_went_back_does_not_leave_a_dead_run_stuck(tmp_path):
    first, _ = stores(tmp_path)
    run_id = queued(first)
    first.update_run(run_id, status="running", worker_id=f"{os.getpid()}-0123abcd", heartbeat_at=LATER)
    observer = Watching(first, (datetime.fromisoformat(LATER) - timedelta(days=400)).isoformat())
    assert observer.look() is True
    assert observer.engine.calls == [run_id]


def test_a_run_without_owner_or_heartbeat_is_recovered_as_before(tmp_path):
    first, _ = stores(tmp_path)
    no_owner, no_heartbeat = queued(first), queued(first)
    first.update_run(no_owner, status="running", worker_id="", heartbeat_at=NOW)
    owner = LocalWorker(first, BlockingEngine(first), 1)
    first.update_run(no_heartbeat, status="running", worker_id=owner.worker_id, heartbeat_at="")
    observer = Watching(first, LATER)
    assert observer.look() is True and observer.look() is True
    assert sorted(observer.engine.calls) == sorted([no_owner, no_heartbeat])


@pytest.mark.parametrize("renewed", [LATER, "2026-11-18T15:00:01+00:00"], ids=["same_clock", "clock_of_the_past"])
def test_a_lease_renewed_while_it_is_judged_is_not_taken(tmp_path, renewed):
    first, second = stores(tmp_path)
    run_id = queued(first)
    first.update_run(run_id, status="running", worker_id="1-0123abcd", heartbeat_at=NOW)

    def judge(run):
        assert (run["id"], run["worker_id"], run["heartbeat_at"]) == (run_id, "1-0123abcd", NOW)
        return second.renew_lease(run_id, "1-0123abcd", now=renewed)

    assert first.recover_running_runs("new", lease_seconds=30, now=LATER, owner_gone=judge) == []
    assert first.get_run(run_id)["status"] == "running"
    assert interruptions(first, run_id) == []


def test_a_lease_that_nobody_can_renew_does_not_lose_the_run(tmp_path, monkeypatch):
    first, _ = stores(tmp_path)
    run_id = queued(first)
    start = threading.Thread.start

    def no_more_threads(thread):
        if thread.name.startswith("multiagent-lease-"):
            raise RuntimeError("can't start new thread")
        start(thread)
    monkeypatch.setattr(threading.Thread, "start", no_more_threads)
    alone = Watching(first, NOW)
    assert alone.look() is True
    done = first.get_run(run_id)
    assert (done["status"], done["worker_id"], alone.engine.calls) == ("completed", "", [run_id])


def test_a_run_executed_outside_the_loop_keeps_its_lease_during_a_long_step(tmp_path):
    first, second = stores(tmp_path)
    run_id = queued(first)
    engine = BlockingEngine(first)
    alone = LocalWorker(first, engine, 0.06, lease_seconds=0.6)
    thread = threading.Thread(target=alone.process_once)
    thread.start()
    try:
        assert engine.started.wait(5)
        claimed = second.get_run(run_id)["heartbeat_at"]
        deadline = time.monotonic() + 10
        while second.get_run(run_id)["heartbeat_at"] == claimed:
            assert time.monotonic() < deadline, "nobody renewed the lease while the step was running"
            time.sleep(0.02)
    finally:
        engine.release.set()
        thread.join(10)
    assert not thread.is_alive()
    done = second.get_run(run_id)
    assert (done["status"], done["worker_id"], engine.calls) == ("completed", "", [run_id])
