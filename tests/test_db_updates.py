"""An update of the person's database happens whole or not at all, and a copy is saved first."""
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing, nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from multiagent.db import database as database_module
from multiagent.db.database import Database, _statements

ROOT = Path(__file__).parents[1]
UPDATES = sorted((ROOT / "migrations").glob("*.sql"))


def database(tmp_path: Path, updates: list[Path] | dict[str, str]) -> Database:
    """The database of ``tmp_path`` for a program that ships these updates."""
    folder = tmp_path / "migrations"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    for path in updates if isinstance(updates, list) else ():
        shutil.copy(path, folder)
    for name, script in updates.items() if isinstance(updates, dict) else ():
        (folder / name).write_text(script, encoding="utf-8")
    return Database(SimpleNamespace(db_path=tmp_path / "data" / "multiagent.db", migrations_dir=folder))


def write(db: Database, sql: str, *values) -> None:
    with db.tx() as conn:
        conn.execute(sql, values)


def rows(path: Path, sql: str) -> list[tuple]:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(sql).fetchall()


NOTES = {"001_notes.sql": "CREATE TABLE notes(text TEXT);"}
TITLES = "ALTER TABLE notes ADD COLUMN title TEXT NOT NULL DEFAULT 'none';"
BROKEN = NOTES | {"002_titles.sql": TITLES, "003_broken.sql": "CREATE TABLE half(x); INSERT INTO missing VALUES(1);"}


def with_a_note(tmp_path: Path) -> Database:
    db = database(tmp_path, NOTES)
    db.migrate()
    write(db, "INSERT INTO notes(text) VALUES(?)", "mine")
    return db


def test_an_update_that_fails_halfway_changes_nothing(tmp_path):
    with_a_note(tmp_path)
    db = database(tmp_path, BROKEN)

    for _ in range(2):  # the second start must find the same database, not the half of the first
        with pytest.raises(RuntimeError, match="003_broken.sql.*missing.*Nothing was changed"):
            db.migrate()
        assert db.schema_version() == 1
        assert rows(db.path, "SELECT * FROM notes") == [("mine",)]
        assert rows(db.path, "SELECT name FROM sqlite_master WHERE name='half'") == []

    fixed = database(tmp_path, BROKEN | {"003_broken.sql": "CREATE TABLE half(x);"})
    assert fixed.migrate() == ["002_titles.sql", "003_broken.sql"]
    assert rows(fixed.path, "SELECT * FROM notes") == [("mine", "none")]


def test_a_copy_is_saved_before_an_update_and_named_when_it_fails(tmp_path):
    db = with_a_note(tmp_path)
    copy = db.path.with_name("multiagent.before-update-from-1.db")
    assert db.migrate() == [] and not copy.exists()  # a new database, or nothing to update: no copy

    with pytest.raises(RuntimeError) as failed:
        database(tmp_path, BROKEN).migrate()
    assert str(copy) in str(failed.value)

    write(db, "INSERT INTO notes(text) VALUES(?)", "later")
    database(tmp_path, NOTES | {"002_titles.sql": TITLES}).migrate()
    assert rows(copy, "SELECT * FROM notes") == [("mine",), ("later",)]  # from just before this update
    assert rows(copy, "SELECT version FROM schema_version") == [(1,)]
    assert rows(copy, "PRAGMA integrity_check") == [("ok",)]
    assert [path.name for path in db.path.parent.glob("*before-update*")] == [copy.name]


def test_no_update_without_its_copy(tmp_path):
    db = with_a_note(tmp_path)
    db.path.with_name("multiagent.before-update-from-1.db").mkdir()  # stands for a full disk or a folder without permission

    with pytest.raises(RuntimeError, match="copy.*Nothing was changed"):
        database(tmp_path, NOTES | {"002_titles.sql": TITLES}).migrate()
    assert db.schema_version() == 1
    assert rows(db.path, "SELECT * FROM notes") == [("mine",)]


@pytest.mark.parametrize("earlier", [bytes(8192), b"not a database" * 999, b""], ids=["zeros", "other", "empty"])
def test_an_earlier_copy_that_cannot_be_read_is_replaced(tmp_path, earlier):
    db = with_a_note(tmp_path)
    copy = db.path.with_name("multiagent.before-update-from-1.db")
    for suffix in ("", "-journal", "-wal"):
        copy.with_name(copy.name + suffix).write_bytes(earlier)

    assert database(tmp_path, NOTES | {"002_titles.sql": TITLES}).migrate() == ["002_titles.sql"]
    assert rows(copy, "SELECT * FROM notes") == [("mine",)]
    assert rows(copy, "PRAGMA integrity_check") == [("ok",)]


def test_an_earlier_copy_open_in_another_program_never_makes_the_start_wait(tmp_path):
    db = with_a_note(tmp_path)
    copy = db.path.with_name("multiagent.before-update-from-1.db")
    with closing(sqlite3.connect(copy, check_same_thread=False)) as viewer:
        viewer.execute("CREATE TABLE theirs(x)")
        viewer.execute("BEGIN IMMEDIATE")
        waited = threading.Event()
        release = threading.Timer(20, lambda: (waited.set(), viewer.rollback()))
        release.start()
        # Windows does not let go of an open file, and says so; elsewhere the new copy takes its place.
        refused = pytest.raises(RuntimeError, match="copy.*Nothing was changed.*close the program") if os.name == "nt" else nullcontext()
        try:
            with refused:
                database(tmp_path, NOTES | {"002_titles.sql": TITLES}).migrate()
        finally:
            release.cancel()
            release.join()
    assert not waited.is_set()
    assert rows(db.path, "SELECT text FROM notes") == [("mine",)]


def test_an_update_that_cannot_be_saved_is_told_like_the_others(tmp_path):
    with_a_note(tmp_path)
    # The rule of the reference is checked at the end, when everything is saved.
    late = "CREATE TABLE child(note INTEGER REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED); INSERT INTO child VALUES(9);"
    db = database(tmp_path, NOTES | {"002_child.sql": "CREATE TABLE parent(id INTEGER PRIMARY KEY);" + late})

    with pytest.raises(RuntimeError, match="FOREIGN KEY.*Nothing was changed.*before-update-from-1.db"):
        db.migrate()
    assert db.schema_version() == 1
    assert rows(db.path, "SELECT name FROM sqlite_master WHERE name IN ('parent','child')") == []


def test_the_updates_only_use_what_works_inside_one_transaction():
    # SQLite ignores PRAGMA foreign_keys there, so the rebuild of a table could delete the rows that depend on it, and a COMMIT
    # would keep half of the updates.
    for path in UPDATES:
        for statement in _statements(path.read_text(encoding="utf-8")):
            words = re.sub(r"--.*", "", statement).split()
            assert not words or words[0].upper() in {"CREATE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE"}, (path.name, statement)


def test_opening_waits_for_the_program_that_is_creating_the_database(tmp_path):
    db = database(tmp_path, NOTES)
    with closing(sqlite3.connect(db.path, check_same_thread=False)) as other:
        other.execute("BEGIN IMMEDIATE")
        other.execute("CREATE TABLE theirs(x)")
        release = threading.Timer(0.5, other.commit)
        release.start()
        try:
            assert db.migrate() == ["001_notes.sql"]
        finally:
            release.join()
    assert rows(db.path, "PRAGMA journal_mode") == [("wal",)]


def test_opening_does_not_wait_for_ever(tmp_path, monkeypatch):
    monkeypatch.setattr(database_module, "_TX_TIMEOUT_SECONDS", 0.2)
    db = database(tmp_path, NOTES)
    with closing(sqlite3.connect(db.path)) as other:
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            db.migrate()
    db.path.write_bytes(b"not a database" * 999)
    with pytest.raises(sqlite3.DatabaseError, match="not a database"):
        db.migrate()


def test_two_programs_that_start_together_both_open_the_database(tmp_path):
    # The slow reading keeps the first program inside its update long enough for the second one to arrive.
    slow = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<2000000) SELECT count(*) FROM n;"
    db = database(tmp_path, {"001_notes.sql": slow + NOTES["001_notes.sql"], "002_titles.sql": TITLES})
    script = ("import sys, time; from pathlib import Path; from types import SimpleNamespace\n"
              "from multiagent.db.database import Database\n"
              "db = Database(SimpleNamespace(db_path=Path(sys.argv[1]), migrations_dir=Path(sys.argv[2])))\n"
              "print('ready', flush=True); sys.stdin.readline(); print(len(db.migrate()))\n")
    programs = [subprocess.Popen([sys.executable, "-c", script, str(db.path), str(db.settings.migrations_dir)], cwd=ROOT,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for _ in range(2)]
    for program in programs:
        assert program.stdout.readline().strip() == "ready"
    for program in programs:
        program.stdin.write("go\n")
        program.stdin.flush()
    answers = [program.communicate(timeout=60) for program in programs]

    assert sorted(out.strip() for out, _ in answers) == ["0", "2"], answers
    assert rows(db.path, "SELECT version FROM schema_version") == [(1,), (2,)]


def test_update_003_keeps_the_usage_already_recorded(tmp_path):
    db = database(tmp_path, UPDATES[:2])
    db.migrate()
    write(db, "INSERT INTO telemetry(id,run_id,step_id,provider,model,model_digest,prompt_id,prompt_version,prompt_sha256,"
              "brand_version,tokens_in,tokens_out,num_ctx,latency_ms,estimated_cost_usd,success,error_type,created_at) "
              "VALUES(7,'r','s','p','m','d','q',2,'h',3,11,12,4096,250,0.5,1,'','old')")

    database(tmp_path, UPDATES).migrate()

    assert rows(db.path, "SELECT id,run_id,step_id,agent_id,attempt,provider,model,model_digest,prompt_id,prompt_version,"
                         "prompt_sha256,brand_version,tokens_in,tokens_out,num_ctx,latency_ms,duration_ms,"
                         "estimated_cost_usd,success,error_type,created_at FROM telemetry") == [
        (7, "r", "s", "", 1, "p", "m", "d", "q", 2, "h", 3, 11, 12, 4096, 250, 250, 0.5, 1, "", "old")]


def test_update_009_opens_the_groups_already_there_and_counts_their_changes(tmp_path):
    db = database(tmp_path, UPDATES[:8])
    db.migrate()
    write(db, "INSERT INTO task_groups(id,title,created_by,created_at,updated_at) VALUES('g','Old','me','old','old')")

    database(tmp_path, UPDATES).migrate()
    assert rows(db.path, "SELECT title,lifecycle_state,revision FROM task_groups") == [("Old", "open", 1)]

    write(db, "UPDATE task_groups SET title='New' WHERE id='g'")
    assert rows(db.path, "SELECT title,lifecycle_state,revision FROM task_groups") == [("New", "open", 2)]
