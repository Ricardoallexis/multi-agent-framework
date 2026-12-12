# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""CER-T01: after ``close()`` nothing of the framework runs or writes, and a temporary local folder can be removed.

Public fixture only: the example ``general`` package in a temporary ``LOCAL_DIR``, in Mock.
"""
from __future__ import annotations

import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.contracts import SocialPostRequest
from multiagent.run_request import RunRequest
from multiagent.services import ApplicationServices
from multiagent.services.errors import ServiceError
from multiagent.services.review_chain import ReviewChainServices


GENERAL = Path(__file__).resolve().parents[1] / "examples" / "bundles" / "general"
REQUEST = {"workflow_id": "collect_summary", "project_name": "Close test",
           "inputs": {"document_text": "A short document with one key point.", "focus": "Key points"}}


def framework_threads() -> list[str]:
    return [thread.name for thread in threading.enumerate()
            if thread.is_alive() and thread.name.startswith("multiagent-")]


def make_services(tmp_path: Path) -> ApplicationServices:
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=True, worker_poll_seconds=0.1,
                        mock_mode=True, gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "gui-token")
    return ApplicationServices.create(settings, bundles={"general": GENERAL}, dry_run=True)


def complete_one_run(services: ApplicationServices) -> str:
    run_id = services.runs.create(RunRequest(**REQUEST), bundle="general")["id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        run = services.runs.get(run_id)
        if run["status"] in {"completed", "failed", "cancelled"}:
            break
        threading.Event().wait(0.05)
    assert services.runs.get(run_id)["status"] == "completed"
    return run_id


@pytest.fixture
def closed(tmp_path):
    before = set(framework_threads())
    services = make_services(tmp_path)
    complete_one_run(services)
    assert set(framework_threads()) - before, "the bundle worker should be alive before close"
    services.runs.close()
    return services, tmp_path, before


def test_close_leaves_no_framework_thread(closed):
    _services, _tmp, before = closed
    assert [name for name in framework_threads() if name not in before] == []


def test_the_local_folder_can_be_removed_and_stays_removed(closed):
    _services, tmp_path, _before = closed
    local = tmp_path / "local"
    assert (local / "data" / "bundles" / "general" / "multiagent.db").exists()
    shutil.rmtree(local)
    assert not local.exists()
    assert not any(tmp_path.rglob("multiagent.db"))


def test_after_close_a_call_does_not_build_the_runtime_of_a_package(tmp_path):
    services = make_services(tmp_path)
    services.runs.close()
    with pytest.raises(ServiceError):
        services.runs.create(RunRequest(**REQUEST), bundle="general")
    assert framework_threads() == []
    assert not (tmp_path / "local" / "data" / "bundles" / "general" / "multiagent.db").exists()


def test_close_does_not_wait_for_a_run_thread_that_needs_the_service(tmp_path, monkeypatch):
    """The plan hook of a finishing run reads the runtimes; ``close`` must not hold the lock the hook needs."""
    before = set(framework_threads())
    services = make_services(tmp_path)
    in_hook, close_called = threading.Event(), threading.Event()
    original = services.runs.close

    def spy():
        close_called.set()
        original()

    def hook(run_id):
        in_hook.set()
        close_called.wait(10)
        threading.Event().wait(0.3)      # let close() take its lock first: the order that used to deadlock
        services.runs.get(run_id)

    monkeypatch.setattr(services.plan_autoadvance, "run_finished", hook)
    monkeypatch.setattr(services.runs, "close", spy)
    services.runs.create(RunRequest(**REQUEST), bundle="general")
    assert in_hook.wait(30)
    started = time.monotonic()
    services.runs.close()
    assert time.monotonic() - started < 10     # the worker waits up to 30 s for a run thread that never ends
    assert [name for name in framework_threads() if name not in before] == []


def test_close_releases_system_and_bundle_database_handles(closed):
    services, _tmp_path, _before = closed
    assert services.system.store.db._pool.entries == []
    assert services.runs._bundle_runtimes["general"].store.db._pool.entries == []


def test_reopen_can_read_with_new_database_handles(closed):
    services, _tmp_path, _before = closed
    services.runs.reopen()
    run = services.runs.create(RunRequest(**REQUEST), bundle="general")
    assert services.runs.get(run["id"])["id"] == run["id"]
    for db in (services.system.store.db,
               *(runtime.store.db for runtime in services.runs._bundle_runtimes.values())):
        with db.connect() as first:
            assert first.execute("SELECT 1").fetchone()[0] == 1
        with db.connect() as second:
            assert second is first
    services.runs.close()


def test_release_bundle_closes_only_its_database(tmp_path):
    services = make_services(tmp_path)
    complete_one_run(services)
    bundle_db = services.runs._bundle_runtimes["general"].store.db
    system_db = services.system.store.db
    services.runs.release_bundle("general")
    assert bundle_db._pool.entries == []
    assert system_db._pool.entries
    services.runs.close()


def test_api_stops_system_worker_before_closing_databases(tmp_path, monkeypatch):
    before = set(framework_threads())
    services = make_services(tmp_path)
    worker = services.system.worker
    db = services.system.store.db
    touched = threading.Event()
    order = []
    original_connect = db.connect
    original_stop = worker.stop
    original_close = services.runs.close

    @contextmanager
    def tracked_connect():
        with original_connect() as connection:
            if threading.current_thread() is worker._thread:
                touched.set()
            yield connection

    def tracked_stop():
        order.append("worker.stop")
        original_stop()

    def tracked_close():
        order.append("runs.close")
        original_close()

    monkeypatch.setattr(db, "connect", tracked_connect)
    monkeypatch.setattr(worker, "stop", tracked_stop)
    monkeypatch.setattr(services.runs, "close", tracked_close)

    with TestClient(create_app(services=services, gui=False), base_url="http://localhost"):
        assert worker._thread is not None and worker._thread.is_alive()
        assert touched.wait(10), "the system worker should touch its database"

    assert order == ["worker.stop", "runs.close"]
    assert not worker._thread.is_alive()
    assert db._pool.entries == []
    assert [name for name in framework_threads() if name not in before] == []
    local = tmp_path / "local"
    shutil.rmtree(local)
    assert not local.exists()


def test_run_finishing_after_api_shutdown_retires_its_database_handles(tmp_path, monkeypatch):
    services = make_services(tmp_path)
    worker = services.system.worker
    db = services.system.store.db
    worker.shutdown_wait_seconds = 0.05
    entered, proceed, finished = threading.Event(), threading.Event(), threading.Event()
    released, errors = [], []
    original_release = worker.store.release_claim

    def blocked_process(_run_id):
        entered.set()
        assert proceed.wait(10)

    def tracked_release(*args, **kwargs):
        released.append(True)
        return original_release(*args, **kwargs)

    def on_finished(_run_id):
        try:
            with db.connect() as conn:
                assert conn.execute("SELECT 1").fetchone()[0] == 1
        except BaseException as exc:
            errors.append(exc)
            raise
        finally:
            finished.set()

    monkeypatch.setattr(worker.engine, "process_run", blocked_process)
    monkeypatch.setattr(worker.store, "release_claim", tracked_release)
    worker.on_finished = on_finished
    run_id = None
    try:
        with TestClient(create_app(services=services, gui=False), base_url="http://localhost"):
            run = services.runs.create(SocialPostRequest(
                project_name="Late close", objective="Create an educational post", topic="KNX"))
            run_id = run["id"]
            assert entered.wait(10), "the system run should start before shutdown"
        assert worker._thread is not None and not worker._thread.is_alive()
        assert worker._active[run_id].is_alive()
    finally:
        proceed.set()
        if run_id is not None:
            assert finished.wait(10), "the run should finish after API shutdown"
            worker._active[run_id].join(10)
            assert not worker._active[run_id].is_alive()

    assert released == [True]
    assert errors == []
    assert db._pool.entries == []
    local = tmp_path / "local"
    shutil.rmtree(local)
    assert not local.exists()


def test_the_review_chain_lock_goes_with_the_app_and_comes_back_with_the_next(tmp_path):
    """ORQ-T72a: the coordinator lock is the app's; another server may take it once the app stops."""
    services = make_services(tmp_path)
    lock = Path(services.settings.db_path).parent / "review-chain.lock"
    with TestClient(create_app(services=services, gui=False), base_url="http://localhost"):
        assert services.review_chain.coordinator and lock.exists()
    assert not services.review_chain.coordinator
    other = ReviewChainServices(services)
    assert other.start() is True
    other.close()
    with TestClient(create_app(services=services, gui=False), base_url="http://localhost"):
        assert services.review_chain.coordinator
    assert not services.review_chain.coordinator
    lock.unlink()
    assert not lock.exists()
