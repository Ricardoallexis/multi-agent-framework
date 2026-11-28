# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""A cached task graph must follow every committed SQLite change."""
from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest

from multiagent.config import Settings
from multiagent.db.database import Database
from multiagent.db.task_store import TaskStore
from multiagent.services import ApplicationServices


def make_tasks(tmp_path: Path, **options):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False,
                        gemini_api_key="", openai_api_key="", openai_enabled=False, **options)
    return ApplicationServices.create(settings, dry_run=True).tasks


def seed(tasks):
    tasks.create_group("G", "Group", actor="user", authorized=True)
    tasks.create_task("G", "A", "First", actor="user")


def ids(tasks):
    return [view["id"] for view in tasks.list_tasks()]


def test_repeated_lists_do_not_read_task_rows(tmp_path):
    tasks = make_tasks(tmp_path)
    seed(tasks)
    assert ids(tasks) == ["A"]
    with patch.object(TaskStore, "list_tasks", side_effect=AssertionError("task rows reread")):
        assert ids(tasks) == ["A"]
        assert [view["id"] for view in tasks.ready_tasks()] == ["A"]
        assert tasks.list_groups()[0]["counts"] == {"ready": 1}
        assert tasks.list_groups()[0]["counts"] == {"ready": 1}
    with patch.object(tasks.store.db, "connect", side_effect=AssertionError("connection leased")):
        assert ids(tasks) == ["A"]
        assert tasks.ready_tasks()[0]["id"] == "A"
        assert tasks.list_groups()[0]["counts"] == {"ready": 1}


def test_same_thread_and_other_thread_commits_invalidate(tmp_path):
    tasks = make_tasks(tmp_path)
    seed(tasks)
    assert ids(tasks) == ["A"]
    tasks.create_task("G", "B", "Second", actor="user")
    assert ids(tasks) == ["A", "B"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(tasks.create_task, "G", "C", "Third", actor="user").result(timeout=10)
    assert ids(tasks) == ["A", "B", "C"]


def test_unrelated_commit_invalidates_without_changing_views(tmp_path):
    tasks = make_tasks(tmp_path)
    seed(tasks)
    before = tasks.list_tasks()
    with tasks.store.transaction() as conn:
        tasks.store.append_event(conn, "test.unrelated", actor="user")
    with patch.object(TaskStore, "list_tasks", wraps=tasks.store.list_tasks) as reads:
        assert tasks.list_tasks() == before
    assert reads.call_count == 1


def test_commit_during_build_is_read_again_and_not_cached(tmp_path, monkeypatch):
    tasks = make_tasks(tmp_path)
    seed(tasks)
    build = tasks._build_public_graph
    inserted = [False]

    def concurrent_commit(kind, conn, read):
        if not inserted[0]:
            inserted[0] = True
            tasks.create_task("G", "B", "Second", actor="user")
        return build(kind, conn, read)

    monkeypatch.setattr(tasks, "_build_public_graph", concurrent_commit)
    assert ids(tasks) == ["A", "B"]
    assert tasks._graph_read is None
    assert ids(tasks) == ["A", "B"]


def test_another_database_and_process_invalidate(tmp_path):
    tasks = make_tasks(tmp_path)
    seed(tasks)
    assert ids(tasks) == ["A"]
    other = make_tasks(tmp_path)
    other.create_task("G", "B", "Second", actor="user")
    assert ids(tasks) == ["A", "B"]
    script = (
        "from multiagent.config import Settings; "
        "from multiagent.services import ApplicationServices; "
        "from pathlib import Path; import sys; "
        "s=Settings(_env_file=None,local_dir=Path(sys.argv[1]),worker_enabled=False,"
        "gemini_api_key='',openai_api_key='',openai_enabled=False); "
        "ApplicationServices.create(s,dry_run=True).tasks.create_task('G','C','Third',actor='user')"
    )
    subprocess.run([sys.executable, "-c", script, str(tmp_path / "local")],
                   check=True, timeout=30, env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])})
    assert ids(tasks) == ["A", "B", "C"]


def test_rollback_does_not_invalidate_and_transaction_read_sees_uncommitted(tmp_path):
    tasks = make_tasks(tmp_path)
    seed(tasks)
    assert ids(tasks) == ["A"]
    with pytest.raises(RuntimeError):
        with tasks.store.transaction() as conn:
            tasks.store.insert_task(conn, "B", "G", "Second", actor="user")
            assert "B" in [view["id"] for view in tasks._list_views(conn)]
            raise RuntimeError("rollback")
    with patch.object(TaskStore, "list_tasks", side_effect=AssertionError("rollback invalidated cache")):
        assert ids(tasks) == ["A"]


def test_returned_nested_values_cannot_mutate_cache(tmp_path):
    tasks = make_tasks(tmp_path)
    seed(tasks)
    first = tasks.list_tasks()[0]
    first["file_scope"].append("changed")
    first["requirements"].append("changed")
    first["lock_policy"]["shared_scope"] = ["changed"]
    assert tasks.list_tasks()[0] != first


@pytest.mark.parametrize("option", ["task_graph_cache", "db_reuse_connections"])
def test_switches_restore_uncached_reads(tmp_path, option):
    tasks = make_tasks(tmp_path, **{option: False})
    seed(tasks)
    assert ids(tasks) == ["A"]
    with patch.object(TaskStore, "list_tasks", wraps=tasks.store.list_tasks) as reads:
        assert ids(tasks) == ["A"]
    assert reads.call_count == 1
    if option == "db_reuse_connections":
        assert tasks.store.db._version_watcher.conn is None


def test_data_version_observes_writer_and_not_rollback(tmp_path):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db"))
    with db.tx() as conn:
        conn.execute("CREATE TABLE sample (id INTEGER)")
    before = db.data_version()
    with db.tx() as conn:
        own_before = conn.execute("PRAGMA data_version").fetchone()[0]
        conn.execute("INSERT INTO sample VALUES (1)")
        own_after = conn.execute("PRAGMA data_version").fetchone()[0]
    assert own_before == own_after
    changed = db.data_version()
    assert changed[0] == before[0] and changed[1] != before[1]
    with pytest.raises(RuntimeError):
        with db.tx() as conn:
            conn.execute("INSERT INTO sample VALUES (2)")
            raise RuntimeError("rollback")
    assert db.data_version() == changed
    db.close()


def test_concurrent_writers_read_their_own_commit(tmp_path):
    tasks = make_tasks(tmp_path)
    seed(tasks)
    ids(tasks)

    def write_and_read(index):
        task_id = f"T{index}"
        tasks.create_task("G", task_id, task_id, actor="user")
        assert task_id in ids(tasks)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(write_and_read, range(8)))
