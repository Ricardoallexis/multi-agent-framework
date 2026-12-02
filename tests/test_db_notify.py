# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Database notices describe committed changes without exposing their contents."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import sqlite3

import pytest

from multiagent.config import Settings
from multiagent.db.database import Database


@pytest.mark.parametrize("pooled", [True, False])
def test_only_committed_writes_notify_and_cancel_survives_close(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    assert not db._subscribers
    assert not db._pool.entries
    seen = []
    cancel = db.subscribe(lambda: seen.append("changed"))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value INTEGER)")
    with db.tx() as conn:
        conn.execute("INSERT INTO items VALUES (1)")
    assert seen == ["changed"]
    with db.connect() as conn:
        conn.execute("SELECT * FROM items").fetchall()
        conn.commit()
    with db.tx() as conn:
        conn.execute("SELECT * FROM items").fetchall()
    with db.connect() as conn:
        conn.execute("INSERT INTO items VALUES (2)")
        conn.rollback()
        conn.commit()
    assert seen == ["changed"]
    with db.connect() as conn:
        conn.execute("INSERT INTO items VALUES (3)")
        conn.commit()
    assert seen == ["changed", "changed"]
    db.close()
    with db.tx() as conn:
        conn.execute("INSERT INTO items VALUES (4)")
    assert len(seen) == 3
    cancel()
    with db.tx() as conn:
        conn.execute("INSERT INTO items VALUES (5)")
    assert len(seen) == 3


def test_notification_is_after_commit_and_bad_callback_cannot_break_write(tmp_path):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db"))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value INTEGER)")
    seen = []
    def observe():
        with ThreadPoolExecutor(max_workers=1) as pool:
            seen.append(pool.submit(lambda: read_value(db)).result(timeout=2))
    db.subscribe(lambda: (_ for _ in ()).throw(RuntimeError("broken observer")))
    db.subscribe(observe)
    with db.tx() as conn:
        conn.execute("INSERT INTO items VALUES (7)")
    assert seen == [7]


def read_value(db):
    with db.connect() as conn:
        return conn.execute("SELECT value FROM items").fetchone()[0]


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_notifies_committed_rows_once(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value INTEGER)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        traced = []
        conn.set_trace_callback(traced.append)
        conn.executescript("SELECT 1;")
        assert seen == []
        conn.executescript("-- Add one row.\nINSERT INTO items VALUES (1);")
        assert seen == ["changed"]
        conn.commit()
        assert seen == ["changed"]

        conn.executescript("BEGIN; INSERT INTO items VALUES (2); COMMIT;")
        assert seen == ["changed", "changed"]
        conn.commit()
        assert seen == ["changed", "changed"]

        conn.executescript("BEGIN; INSERT INTO items VALUES (3); ROLLBACK;")
        conn.commit()
        assert seen == ["changed", "changed"]

        conn.executescript("BEGIN; INSERT INTO items VALUES (4); COMMIT; "
                           "BEGIN; INSERT INTO items VALUES (5); ROLLBACK;")
        assert seen == ["changed", "changed", "changed"]
        conn.commit()
        assert seen == ["changed", "changed", "changed"]
        conn.execute("SELECT 1")
        assert traced[-1] == "SELECT 1"


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_defers_open_transactions_and_discards_rollbacks(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value INTEGER)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript("BEGIN; INSERT INTO items VALUES (1);")
        assert seen == []
        conn.commit()
        assert seen == ["changed"]

        conn.executescript("BEGIN; INSERT INTO items VALUES (2);")
        assert seen == ["changed"]
        conn.rollback()
        conn.commit()
        assert seen == ["changed"]

        conn.executescript("BEGIN; INSERT INTO items VALUES (3); ROLLBACK;")
        conn.commit()
        assert seen == ["changed"]


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_notifies_committed_prefix_on_error(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value INTEGER)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.executescript("INSERT INTO items VALUES (1); INSERT INTO missing VALUES (2);")
        assert seen == ["changed"]
        conn.commit()
        assert seen == ["changed"]

        with pytest.raises(sqlite3.OperationalError):
            conn.executescript("BEGIN; INSERT INTO items VALUES (2); COMMIT; "
                               "INSERT INTO missing VALUES (3);")
        assert seen == ["changed", "changed"]


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_reports_implicit_commit_of_pending_rows(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value INTEGER)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.execute("INSERT INTO items VALUES (1)")
        conn.executescript("SELECT 1;")
        assert seen == ["changed"]
        conn.commit()
        assert seen == ["changed"]


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_rolled_back_savepoint_does_not_notify(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value TEXT)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript('SAVEPOINT "MiXeD"; INSERT INTO items VALUES (\'discarded\'); '
                           'ROLLBACK TO "mixed"; RELEASE "MIXED";')
        assert seen == []
        assert conn.execute("SELECT value FROM items").fetchall() == []
        conn.commit()
        assert seen == []


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_keeps_prior_autocommit_notice_after_savepoint_rollback(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value TEXT)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript("INSERT INTO items VALUES ('kept'); SAVEPOINT s; "
                           "INSERT INTO items VALUES ('discarded'); ROLLBACK TO s; RELEASE s;")
        assert seen == ["changed"]
        assert [row[0] for row in conn.execute("SELECT value FROM items")] == ["kept"]


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_commits_rows_outside_rolled_back_savepoint(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value TEXT)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript("BEGIN; INSERT INTO items VALUES ('kept'); SAVEPOINT s; "
                           "INSERT INTO items VALUES ('discarded'); ROLLBACK TO s; COMMIT;")
        assert seen == ["changed"]
        assert [row[0] for row in conn.execute("SELECT value FROM items")] == ["kept"]
        conn.commit()
        assert seen == ["changed"]


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_nested_savepoint_rollback_discards_all_rows(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value TEXT)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript("SAVEPOINT outer_sp; INSERT INTO items VALUES ('one'); "
                           "SAVEPOINT inner_sp; INSERT INTO items VALUES ('two'); "
                           "ROLLBACK TRANSACTION TO SAVEPOINT outer_sp; RELEASE SAVEPOINT outer_sp;")
        assert seen == []
        assert conn.execute("SELECT value FROM items").fetchall() == []
        conn.executescript("SAVEPOINT outer_sp; INSERT INTO items VALUES ('one'); "
                           "SAVEPOINT inner_sp; INSERT INTO items VALUES ('two'); "
                           "ROLLBACK TO inner_sp; ROLLBACK TO outer_sp; RELEASE outer_sp;")
        assert seen == []
        assert conn.execute("SELECT value FROM items").fetchall() == []


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_open_rolled_back_savepoint_does_not_notify_on_commit(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value TEXT)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript("SAVEPOINT s; INSERT INTO items VALUES ('discarded'); ROLLBACK TO s;")
        assert seen == []
        conn.commit()
        assert seen == []
        assert conn.execute("SELECT value FROM items").fetchall() == []


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_triggered_insert_notifies_once(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.executescript("CREATE TABLE items (value TEXT); CREATE TABLE audit (value TEXT); "
                           "CREATE TRIGGER audit_item AFTER INSERT ON items BEGIN "
                           "INSERT INTO audit VALUES (new.value); END;")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript("INSERT INTO items VALUES ('kept');")
        assert seen == ["changed"]
        assert [row[0] for row in conn.execute("SELECT value FROM audit")] == ["kept"]
        conn.commit()
        assert seen == ["changed"]


@pytest.mark.parametrize("pooled", [True, False])
@pytest.mark.parametrize("rollback", ["ROLLBACK /* note */ TO s",
                                       "ROLLBACK -- note\n TO s"])
def test_executescript_commented_rollback_to_keeps_prior_row(tmp_path, pooled, rollback):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value TEXT)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript("BEGIN; INSERT INTO items VALUES ('kept'); SAVEPOINT s; "
                           f"INSERT INTO items VALUES ('discarded'); {rollback}; RELEASE s; COMMIT;")
        assert seen == ["changed"]
        assert [row[0] for row in conn.execute("SELECT value FROM items")] == ["kept"]
        conn.commit()
        assert seen == ["changed"]


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_commented_savepoint_commands_keep_prior_row(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value TEXT)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript("BEGIN; INSERT INTO items VALUES ('kept'); "
                           "SAVEPOINT /* note */ s; INSERT INTO items VALUES ('discarded'); "
                           "ROLLBACK TO /* note */ s; RELEASE /* note */ s; COMMIT;")
        assert seen == ["changed"]
        assert [row[0] for row in conn.execute("SELECT value FROM items")] == ["kept"]


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_commented_release_does_not_leave_stale_savepoint(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value TEXT)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript("SAVEPOINT s; RELEASE /* note */ s; BEGIN; "
                           "INSERT INTO items VALUES ('kept'); SAVEPOINT /* note */ s; "
                           "INSERT INTO items VALUES ('discarded'); ROLLBACK TO s; COMMIT;")
        assert seen == ["changed"]
        assert [row[0] for row in conn.execute("SELECT value FROM items")] == ["kept"]


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_release_inner_savepoint_commits_row(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value TEXT)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript("BEGIN; SAVEPOINT a; SAVEPOINT b; "
                           "INSERT INTO items VALUES ('kept'); RELEASE b; COMMIT;")
        assert seen == ["changed"]
        assert [row[0] for row in conn.execute("SELECT value FROM items")] == ["kept"]


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_repeated_rollback_to_discards_both_rows(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value TEXT)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript("BEGIN; SAVEPOINT a; INSERT INTO items VALUES ('first'); "
                           "ROLLBACK TO a; INSERT INTO items VALUES ('second'); "
                           "ROLLBACK TO a; COMMIT;")
        assert seen == []
        assert conn.execute("SELECT value FROM items").fetchall() == []


@pytest.mark.parametrize("pooled", [True, False])
def test_executescript_repeated_rollback_to_keeps_prior_row(tmp_path, pooled):
    db = Database(Settings(_env_file=None, local_dir=tmp_path, db_path=tmp_path / "test.db",
                           db_reuse_connections=pooled))
    with db.tx() as conn:
        conn.execute("CREATE TABLE items (value TEXT)")
    seen = []
    db.subscribe(lambda: seen.append("changed"))

    with db.connect() as conn:
        conn.executescript("BEGIN; INSERT INTO items VALUES ('kept'); SAVEPOINT a; "
                           "INSERT INTO items VALUES ('discarded'); ROLLBACK TO a; "
                           "ROLLBACK TO a; COMMIT;")
        assert seen == ["changed"]
        assert [row[0] for row in conn.execute("SELECT value FROM items")] == ["kept"]
