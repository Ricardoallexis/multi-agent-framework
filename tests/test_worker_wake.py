# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The dispatcher responds to local commits and still performs periodic maintenance."""
from __future__ import annotations

import threading
import time

from multiagent.worker import LocalWorker
from test_worker_concurrency import BlockingEngine, queued, stores


class Notices:
    def __init__(self):
        self.callbacks = []

    def subscribe(self, callback):
        self.callbacks.append(callback)
        return lambda: self.callbacks.remove(callback)

    def send(self):
        for callback in tuple(self.callbacks):
            callback()


class IdleStore:
    def __init__(self, db):
        self.db = db
        self.claims = 0
        self.maintenance = 0
        self.renewals = 0
        self.first = threading.Event()

    def recover_running_runs(self, *args, **kwargs):
        self.maintenance += 1
        return []

    def claim_queued_run(self, *args, **kwargs):
        self.claims += 1
        self.first.set()
        return None

    def renew_lease(self, *args, **kwargs):
        self.renewals += 1


class IdleEngine:
    def __init__(self):
        self.checks = 0

    def check_approval_deadlines(self):
        self.checks += 1


def test_commit_wakes_worker_with_long_poll(tmp_path):
    store, _ = stores(tmp_path)
    engine = BlockingEngine(store)
    worker = LocalWorker(store, engine, poll_seconds=30, lease_seconds=90)
    initial_pass_done = threading.Event()
    original_note_queue = worker._note_queue

    def note_queue(policy, slots):
        original_note_queue(policy, slots)
        initial_pass_done.set()

    worker._note_queue = note_queue
    worker.start()
    try:
        assert initial_pass_done.wait(2), "the initial empty claim did not finish"
        run_id = queued(store)
        assert engine.started.wait(2)
        assert engine.calls == [run_id]
    finally:
        engine.release.set()
        worker.stop()


def test_finished_thread_wakes_next_queued_run_with_long_poll(tmp_path, monkeypatch):
    store, _ = stores(tmp_path)
    engine = BlockingEngine(store, expected=2)
    engine.release.set()
    first, second = queued(store), queued(store)
    in_hook, release_hook = threading.Event(), threading.Event()

    def on_finished(run_id):
        if run_id == first:
            in_hook.set()
            assert release_hook.wait(5), "test did not release the finish hook"

    worker = LocalWorker(store, engine, poll_seconds=30, lease_seconds=90,
                         concurrency=1, on_finished=on_finished)
    saw_live_thread = threading.Event()
    original_is_alive = threading.Thread.is_alive

    def observe_live_thread(thread):
        alive = original_is_alive(thread)
        if (alive and in_hook.is_set() and threading.current_thread() is worker._thread
                and thread is worker._active.get(first)):
            saw_live_thread.set()
        return alive

    monkeypatch.setattr(threading.Thread, "is_alive", observe_live_thread)
    worker.start()
    try:
        assert in_hook.wait(2)
        assert saw_live_thread.wait(2), "the dispatcher did not observe the first live thread"
        assert engine.calls == [first]
        release_hook.set()
        assert engine.started.wait(1), "the next queued run waited for the periodic poll"
        assert engine.calls == [first, second]
    finally:
        release_hook.set()
        worker.stop()


def test_finished_signal_keeps_slot_until_thread_exits(tmp_path):
    store, _ = stores(tmp_path)
    engine = BlockingEngine(store)
    engine.release.set()
    run_id = queued(store)
    signaled, leave_thread, stopped = threading.Event(), threading.Event(), threading.Event()
    worker = LocalWorker(store, engine, poll_seconds=30, lease_seconds=90,
                         shutdown_wait_seconds=2)
    original = worker._run_thread

    def wait_after_signal(run, held):
        original(run, held)
        signaled.set()
        assert leave_thread.wait(5), "test did not release the run thread"

    worker._run_thread = wait_after_signal
    worker.start()
    stopper = None
    try:
        assert signaled.wait(2)
        stopper = threading.Thread(target=lambda: (worker.stop(), stopped.set()))
        stopper.start()
        assert not stopped.wait(0.15)
        assert run_id in worker._active
        assert worker._active[run_id].is_alive()
        leave_thread.set()
        assert stopped.wait(2)
        stopper.join(2)
        assert run_id not in worker._active
    finally:
        leave_thread.set()
        worker.stop()
        if stopper is not None:
            stopper.join(2)


def test_burst_is_coalesced_and_does_not_repeat_maintenance():
    notices = Notices()
    store = IdleStore(notices)
    engine = IdleEngine()
    worker = LocalWorker(store, engine, poll_seconds=30, lease_seconds=90)
    worker.start()
    try:
        assert store.first.wait(1)
        for _ in range(100):
            notices.send()
        time.sleep(0.18)
        assert store.claims <= 5
        assert engine.checks == 1
        assert store.maintenance == 2  # start recovery and first periodic pass
    finally:
        started = time.monotonic()
        worker.stop()
        assert time.monotonic() - started < 1
    assert notices.callbacks == []


def test_polling_fallback_when_subscription_fails():
    class BrokenNotices:
        def subscribe(self, callback):
            raise RuntimeError("notifications unavailable")

    store = IdleStore(BrokenNotices())
    worker = LocalWorker(store, IdleEngine(), poll_seconds=0.03)
    worker.start()
    try:
        assert store.first.wait(1)
        first = store.claims
        time.sleep(0.1)
        assert store.claims > first
    finally:
        worker.stop()


def test_busy_worker_does_not_claim_or_renew_on_each_notice():
    class Active:
        def is_alive(self):
            return True

    notices = Notices()
    store = IdleStore(notices)
    worker = LocalWorker(store, IdleEngine(), poll_seconds=0.25, shutdown_wait_seconds=0)
    worker._active["running"] = Active()
    worker.start()
    try:
        time.sleep(0.05)
        assert store.renewals == 1
        for _ in range(100):
            notices.send()
        time.sleep(0.12)
        assert store.renewals == 1
        assert store.claims == 0
        time.sleep(0.18)
        assert store.renewals >= 2
    finally:
        worker.stop()
