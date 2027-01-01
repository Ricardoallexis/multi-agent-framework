# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Database-backed SSE follows local commits and retains its polling fallback."""
from __future__ import annotations

import asyncio
import threading
import time

import pytest

from multiagent.config import Settings
from multiagent.db.database import Database
from multiagent.gui import events


@pytest.fixture(autouse=True)
def clear_shutdown():
    events.reset_shutdown()
    yield
    events.reset_shutdown()


def database(tmp_path):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db"))
    with db.tx() as conn:
        conn.execute("CREATE TABLE run_events (id INTEGER PRIMARY KEY, run_id TEXT, ts TEXT, "
                     "event_type TEXT, payload_json TEXT)")
        conn.execute("CREATE TABLE project_seq (seq INTEGER)")
        conn.execute("INSERT INTO project_seq VALUES (0)")
    return db


def test_run_stream_wakes_and_unsubscribes(tmp_path, monkeypatch):
    db = database(tmp_path)
    store = type("Store", (), {"db": db})()
    read = threading.Event()
    original = events.read_after
    def observed(*args):
        result = original(*args)
        read.set()
        return result
    monkeypatch.setattr(events, "read_after", observed)

    async def scenario():
        stream = events.stream(store, after=0, poll=30, heartbeat=60, max_seconds=0)
        assert await anext(stream) == ": connected\n\n"
        next_chunk = asyncio.create_task(anext(stream))
        assert await asyncio.to_thread(read.wait, 1)
        with db.tx() as conn:
            conn.execute("INSERT INTO run_events VALUES (1, 'run', 'now', 'ready', '{}')")
        assert (await asyncio.wait_for(next_chunk, 2)).startswith("id: 1\nevent: ready")
        await stream.aclose()
        assert not db._subscribers
    asyncio.run(scenario())


def test_project_stream_wakes_and_unsubscribes(tmp_path):
    db = database(tmp_path)
    read = threading.Event()
    def latest():
        with db.connect() as conn:
            seq = conn.execute("SELECT seq FROM project_seq").fetchone()[0]
        read.set()
        return seq

    async def scenario():
        stream = events.stream_project(latest, after=0, interval=30, heartbeat=60,
                                       max_seconds=0, database=db)
        assert await anext(stream) == ": connected\n\n"
        next_chunk = asyncio.create_task(anext(stream))
        assert await asyncio.to_thread(read.wait, 1)
        with db.tx() as conn:
            conn.execute("UPDATE project_seq SET seq=1")
        assert await asyncio.wait_for(next_chunk, 2) == 'event: project\ndata: {"seq":1}\n\n'
        await stream.aclose()
        assert not db._subscribers
    asyncio.run(scenario())


@pytest.mark.parametrize("project", [False, True])
def test_poll_and_shutdown_remain_when_subscription_fails(tmp_path, monkeypatch, project):
    db = database(tmp_path)
    monkeypatch.setattr(db, "subscribe", lambda callback: (_ for _ in ()).throw(RuntimeError("off")))
    read = threading.Event()
    def latest():
        with db.connect() as conn:
            result = conn.execute("SELECT seq FROM project_seq").fetchone()[0]
        read.set()
        return result
    original = events.read_after
    def observed(*args):
        result = original(*args)
        read.set()
        return result
    monkeypatch.setattr(events, "read_after", observed)

    async def scenario():
        stream = (events.stream_project(latest, after=0, interval=0.02, heartbeat=60,
                                        max_seconds=0, database=db) if project else
                  events.stream(type("Store", (), {"db": db})(), after=0, poll=0.02,
                                heartbeat=60, max_seconds=0))
        assert await anext(stream) == ": connected\n\n"
        next_chunk = asyncio.create_task(anext(stream))
        assert await asyncio.to_thread(read.wait, 1)
        with db.tx() as conn:
            if project:
                conn.execute("UPDATE project_seq SET seq=1")
            else:
                conn.execute("INSERT INTO run_events VALUES (1, 'run', 'now', 'ready', '{}')")
        assert "event: project" in await asyncio.wait_for(next_chunk, 2) if project else \
            "event: ready" in await asyncio.wait_for(next_chunk, 2)
        events.request_shutdown()
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(anext(stream), 1)
        assert not db._subscribers
    asyncio.run(scenario())


class FakeDatabase:
    def __init__(self):
        self.notify = None

    def subscribe(self, notify):
        self.notify = notify
        return lambda: setattr(self, "notify", None)


def test_spacing_has_no_delay_after_idle():
    assert events._spacing_remaining(1.0, 1.025) == 0
    assert events._spacing_remaining(1.0, 2.0) == 0


@pytest.mark.parametrize("project", [False, True])
@pytest.mark.parametrize("pattern", ["idle", "burst", "continuous", "last", "during_read", "shutdown"])
def test_woken_streams_coalesce_without_losing_updates(monkeypatch, project, pattern):
    db = FakeDatabase()
    state = {"seq": 0, "reads": 0}
    first_read = threading.Event()
    second_read = threading.Event()
    release_read = threading.Event()

    def read_after(_store, cursor, _limit, _run_id):
        seq = state["seq"]
        record_read()
        block_second_read()
        return ([{"id": seq, "run_id": "run", "ts": "now", "type": "ready", "payload": {}}]
                if seq > cursor else [])

    def latest():
        seq = state["seq"]
        record_read()
        block_second_read()
        return seq

    def block_second_read():
        if pattern == "during_read" and state["reads"] == 2:
            second_read.set()
            assert release_read.wait(1)

    def record_read():
        state["reads"] += 1
        first_read.set()

    monkeypatch.setattr(events, "read_after", read_after)
    if pattern in ("idle", "burst", "shutdown"):
        monkeypatch.setattr(events, "_READ_SPACING", 0.2)

    async def scenario():
        source = (events.stream_project(latest, after=0, interval=30, heartbeat=60,
                                        max_seconds=0, database=db) if project else
                  events.stream(type("Store", (), {"db": db})(), after=0, poll=30,
                                heartbeat=60, max_seconds=0))
        chunks = []

        async def consume():
            async for chunk in source:
                chunks.append(chunk)

        consumer = asyncio.create_task(consume())
        assert await asyncio.to_thread(first_read.wait, 1)
        await asyncio.sleep(0.005)
        baseline = state["reads"]
        assert db.notify is not None
        try:
            if pattern == "idle":
                await asyncio.sleep(0.21)
                state["seq"] = 1
                sent = time.monotonic()
                db.notify()
                await asyncio.wait_for(wait_for_seq(chunks, 1), 1)
                assert time.monotonic() - sent < 0.1
                assert state["reads"] - baseline == 1
            elif pattern == "burst":
                sent = time.monotonic()
                seq = 0
                while time.monotonic() - sent < 0.1:   # half the spacing: a short sleep can take a whole clock step
                    seq += 1
                    state["seq"] = seq
                    db.notify()
                    await asyncio.sleep(0.0005)
                await asyncio.wait_for(wait_for_seq(chunks, seq), 1)
                assert state["reads"] - baseline <= 2
            elif pattern == "continuous":
                sent = time.monotonic()
                seq = 0
                while time.monotonic() - sent < 0.19:
                    seq += 1
                    state["seq"] = seq
                    db.notify()
                    await asyncio.sleep(0.002)
                await asyncio.wait_for(wait_for_seq(chunks, seq), 1)
                assert state["reads"] - baseline <= 9
            elif pattern == "last":
                state["seq"] = 1
                db.notify()
                await asyncio.wait_for(wait_for_seq(chunks, 1), 1)
                state["seq"] = 2
                db.notify()
                await asyncio.wait_for(wait_for_seq(chunks, 2), 1)
                assert state["reads"] - baseline == 2
            elif pattern == "during_read":
                state["seq"] = 1
                db.notify()
                assert await asyncio.to_thread(second_read.wait, 1)
                state["seq"] = 2
                db.notify()
                release_read.set()
                await asyncio.wait_for(wait_for_seq(chunks, 2), 1)
                assert state["reads"] - baseline == 2
            else:
                state["seq"] = 1
                db.notify()
                await asyncio.sleep(0.025)
                assert state["reads"] == baseline
                stopped = time.monotonic()
                events.request_shutdown()
                await asyncio.wait_for(consumer, 0.1)
                assert time.monotonic() - stopped < 0.1
                assert state["reads"] == baseline
        finally:
            release_read.set()
            events.request_shutdown()
            await asyncio.wait_for(consumer, 1)
            assert db.notify is None

    asyncio.run(scenario())


def test_run_stream_drains_full_pages_without_spacing(monkeypatch):
    db = FakeDatabase()
    first_read = threading.Event()
    ready = False
    cursors = []

    def read_after(_store, cursor, limit, _run_id):
        cursors.append(cursor)
        first_read.set()
        if not ready:
            return []
        return [{"id": seq, "run_id": "run", "ts": "now", "type": "ready", "payload": {}}
                for seq in range(cursor + 1, min(cursor + limit, 6) + 1)]

    monkeypatch.setattr(events, "read_after", read_after)
    monkeypatch.setattr(events, "BATCH", 2)
    monkeypatch.setattr(events, "_READ_SPACING", 0.2)

    async def scenario():
        nonlocal ready
        source = events.stream(type("Store", (), {"db": db})(), after=0, poll=30,
                               heartbeat=60, max_seconds=0)
        chunks = []

        async def consume():
            async for chunk in source:
                chunks.append(chunk)

        consumer = asyncio.create_task(consume())
        assert await asyncio.to_thread(first_read.wait, 1)
        await asyncio.sleep(0.21)
        assert db.notify is not None
        try:
            ready = True
            sent = time.monotonic()
            db.notify()
            await asyncio.wait_for(wait_for_seq(chunks, 6), 1)
            assert time.monotonic() - sent < 0.1
            assert cursors[:4] == [0, 0, 2, 4]
        finally:
            events.request_shutdown()
            await asyncio.wait_for(consumer, 1)
            assert db.notify is None

    asyncio.run(scenario())


async def wait_for_seq(chunks, seq):
    while not any(f'"seq":{seq}' in chunk or f'"id":{seq}' in chunk for chunk in chunks):
        await asyncio.sleep(0.001)
