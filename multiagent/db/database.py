from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import weakref
from contextlib import closing, contextmanager, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from ..config import Settings


_CLOCK_LOCK = threading.Lock()
_LAST_UTCNOW: datetime | None = None


def utcnow() -> str:
    """Keep timestamps ordered when the system clock repeats a microsecond."""
    global _LAST_UTCNOW
    with _CLOCK_LOCK:
        now = datetime.now(timezone.utc)
        if _LAST_UTCNOW is not None and now <= _LAST_UTCNOW:
            now = _LAST_UTCNOW + timedelta(microseconds=1)
        _LAST_UTCNOW = now
        return now.isoformat()


_DATABASES: weakref.WeakSet[Database] = weakref.WeakSet()
_WRITE_LOCKS: weakref.WeakValueDictionary[Path, Any] = weakref.WeakValueDictionary()
_WRITE_LOCKS_GUARD = threading.Lock()
_TX_TIMEOUT_SECONDS = 30
_POOL_LIMIT = 32


def _write_lock(path: Path) -> Any:
    with _WRITE_LOCKS_GUARD:
        lock = _WRITE_LOCKS.get(path)
        if lock is None:
            lock = threading.Lock()
            _WRITE_LOCKS[path] = lock
        return lock


# What executescript() traces, read the way SQLite does: quoted text stays, comments become a space.
_SQL_QUOTED = r'''"(?:[^"]|"")*"|'(?:[^']|'')*'|`(?:[^`]|``)*`|\[(?:[^]]|\]\])*\]'''
_SQL_COMMENTS = re.compile(rf"({_SQL_QUOTED})|(--[^\n]*|/\*.*?\*/)", re.DOTALL)
_SQL_COMMAND = re.compile(r"[A-Za-z]+")
_SAVEPOINT_TARGETS = {
    command: re.compile(prefix + rf"({_SQL_QUOTED}|[^\s;]+)", re.IGNORECASE)
    for command, prefix in (("ROLLBACK", r"ROLLBACK(?:\s+TRANSACTION)?\s+TO(?:\s+SAVEPOINT)?\s+"),
                            ("RELEASE", r"RELEASE(?:\s+SAVEPOINT)?\s+"),
                            ("SAVEPOINT", r"SAVEPOINT\s+"))
}
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _use_wal(conn: sqlite3.Connection) -> None:
    """Turn WAL on. In a new file SQLite refuses at once while another program writes, whatever the timeout says."""
    deadline = time.monotonic() + _TX_TIMEOUT_SECONDS
    while True:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode != sqlite3.SQLITE_BUSY or time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def _statements(script: str) -> Iterator[str]:
    """Split a script. ``executescript()`` would commit, and end the transaction of its caller."""
    statement = ""
    for part in re.split(r"(?<=;)", script):
        statement += part
        if sqlite3.complete_statement(statement):
            yield statement
            statement = ""
    if statement.strip():
        yield statement


class _NotifyingConnection(sqlite3.Connection):
    """Signal committed row changes, including writes made through a direct lease."""

    def set_trace_callback(self, trace_callback: Any) -> None:
        self._trace_callback = trace_callback
        super().set_trace_callback(trace_callback)

    def _run_script(self, run: Callable[[], sqlite3.Cursor]) -> sqlite3.Cursor:
        reported = self._reported_changes
        committed = False
        previous: tuple[str, bool, str | None] | None = None
        savepoints: list[tuple[str, int, int]] = []
        implicit_commit = self.in_transaction
        user_trace = getattr(self, "_trace_callback", None)

        def savepoint_index(name: str) -> int | None:
            for index in range(len(savepoints) - 1, -1, -1):
                if savepoints[index][0] == name:
                    return index
            return None

        def settle(succeeded: bool = True) -> None:
            nonlocal reported, committed, previous, implicit_commit
            # total_changes includes rolled-back rows, so account for a statement
            # only after its transaction outcome is known.
            if implicit_commit and not self.in_transaction:
                committed |= self.total_changes != reported
                reported = self.total_changes
                implicit_commit = False
            if previous is None:
                return
            command, started_in_transaction, name = previous
            previous = None
            if not succeeded and self.in_transaction and command in {
                "SAVEPOINT", "ROLLBACK", "RELEASE", "COMMIT", "END"
            }:
                return
            rolled_back = command == "ROLLBACK" and not self.in_transaction
            if rolled_back:
                savepoints.clear()
                reported = self.total_changes
            elif command == "SAVEPOINT" and self.in_transaction:
                if name is None:
                    savepoints.clear()
                else:
                    savepoints.append((name, self.total_changes, reported))
            elif command == "ROLLBACK" and self.in_transaction:
                index = savepoint_index(name) if name is not None else None
                if index is None:
                    # An unknown target may invalidate any tracked nested savepoint.
                    savepoints.clear()
                else:
                    _, opened_at, reported_at_open = savepoints[index]
                    # Nested rollbacks may already have accounted for some rows.
                    reported = reported_at_open + self.total_changes - opened_at
                    del savepoints[index + 1:]
                    savepoints[index] = (name, self.total_changes, reported)
            elif command == "RELEASE":
                index = savepoint_index(name) if name is not None else None
                if index is None:
                    savepoints.clear()
                else:
                    del savepoints[index:]
            if self.in_transaction:
                return
            savepoints.clear()
            if not rolled_back and (
                not started_in_transaction or command in {"COMMIT", "END", "RELEASE"}
            ):
                committed |= self.total_changes != reported
            reported = self.total_changes

        def trace(statement: str) -> None:
            nonlocal previous
            sql = _SQL_COMMENTS.sub(lambda match: " " if match.group(2) else match.group(1), statement).lstrip()
            match = _SQL_COMMAND.match(sql)
            command = match.group(0).upper() if match is not None else ""
            if command:
                settle()
                name = None
                if command in _SAVEPOINT_TARGETS:
                    named = _SAVEPOINT_TARGETS[command].match(sql)
                    if named is not None:
                        name = named.group(1)
                        if name[0] in {'"', "'", "`", "["}:
                            closing = "]" if name[0] == "[" else name[0]
                            name = name[1:-1].replace(closing * 2, closing)
                        name = name.translate(_ASCII_LOWER)
                previous = (command, self.in_transaction, name)
            if user_trace is not None:
                user_trace(statement)

        super().set_trace_callback(trace)
        succeeded = False
        try:
            result = run()
            succeeded = True
            return result
        finally:
            settle(succeeded)
            super().set_trace_callback(user_trace)
            self._reported_changes = reported
            if committed:
                database = self._database_ref()
                if database is not None:
                    database._notify()

    def executescript(self, script: str) -> sqlite3.Cursor:
        return self._run_script(lambda: sqlite3.Connection.executescript(self, script))

    def commit(self) -> None:
        changed = self.total_changes != self._reported_changes
        super().commit()
        self._reported_changes = self.total_changes
        if changed:
            database = self._database_ref()
            if database is not None:
                database._notify()

    def rollback(self) -> None:
        super().rollback()
        self._reported_changes = self.total_changes


class _PooledConnection(_NotifyingConnection):
    """Remember cursors so a returned handle cannot keep a WAL read snapshot."""

    def cursor(self, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        cursor = super().cursor(*args, **kwargs)
        self._cursors.add(cursor)
        return cursor

    def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql: str, parameters: Any) -> sqlite3.Cursor:
        return self.cursor().executemany(sql, parameters)

    def executescript(self, script: str) -> sqlite3.Cursor:
        return self._run_script(lambda: self.cursor().executescript(script))

    def release_cursors(self) -> None:
        for cursor in tuple(self._cursors):
            cursor.close()
        self._cursors.clear()


class _Entry:
    def __init__(self, conn: _PooledConnection, owner: threading.Thread):
        self.conn = conn
        self.owner = weakref.ref(owner)
        self.busy = True
        self.retire = False


class _Pool:
    def __init__(self):
        self.lock = threading.Lock()
        self.entries: list[_Entry] = []
        self.generation = 0
        self.closed = False

    def close_all(self, *, mark_closed: bool = True) -> None:
        with self.lock:
            if mark_closed:
                self.closed = True
            self.generation += 1
            retained = []
            for entry in self.entries:
                owner = entry.owner()
                if entry.busy and owner is not None and owner.is_alive():
                    entry.retire = True
                    retained.append(entry)
                else:
                    entry.conn.close()
            self.entries = retained


class Database:
    """Simple SQLite access without premature repository abstractions."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.path = settings.db_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._pool = _Pool()
        self._subscribers: dict[int, Callable[[], None]] | None = None
        self._next_subscription = 0
        self._finalizer = weakref.finalize(self, self._pool.close_all)
        _DATABASES.add(self)
        # Called with (run_id, event_type, payload, event_id) after a run event is stored (CAP-T21: the OpenTelemetry
        # spans follow the domain events). Best effort: whatever a listener raises never reaches the writer.
        self.event_listeners: list[Callable[[str, str, dict[str, Any], int | None], None]] = []

    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Call back after this database commits row changes; return an unsubscribe function."""
        with self._pool.lock:
            if self._subscribers is None:
                self._subscribers = {}
            self._next_subscription += 1
            key = self._next_subscription
            self._subscribers[key] = callback

        def cancel() -> None:
            with self._pool.lock:
                self._subscribers.pop(key, None)

        return cancel

    def _notify(self) -> None:
        if not self._subscribers:
            return
        with self._pool.lock:
            callbacks = tuple(self._subscribers.values())
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Lease a thread-owned handle; nested leases use separate handles."""
        pooled = getattr(self.settings, "db_reuse_connections", True)
        if not pooled:
            self._pool.close_all(mark_closed=False)
        entry = None
        if pooled:
            owner = threading.current_thread()
            with self._pool.lock:
                for stale in tuple(self._pool.entries):
                    thread = stale.owner()
                    if thread is None or not thread.is_alive():
                        stale.conn.close()
                        self._pool.entries.remove(stale)
                for candidate in self._pool.entries:
                    if candidate.owner() is owner and not candidate.busy:
                        entry = candidate
                        entry.busy = True
                        entry.retire |= self._pool.closed
                        break
                generation = self._pool.generation
                was_closed = self._pool.closed
        if entry is None:
            conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False,
                                   factory=_PooledConnection if pooled else _NotifyingConnection)
            conn._database_ref = weakref.ref(self)
            conn._reported_changes = conn.total_changes
            if pooled:
                conn._cursors = weakref.WeakSet()
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                _use_wal(conn)
                conn.execute("PRAGMA synchronous=NORMAL")
            except BaseException:
                conn.close()
                raise
            if pooled:
                entry = _Entry(conn, owner)
                with self._pool.lock:
                    entry.retire = (was_closed or self._pool.closed or generation != self._pool.generation
                                    or len(self._pool.entries) >= _POOL_LIMIT)
                    self._pool.entries.append(entry)
        else:
            conn = entry.conn
        try:
            yield conn
        finally:
            if pooled:
                try:
                    conn.release_cursors()
                    if conn.in_transaction:
                        conn.rollback()
                finally:
                    with self._pool.lock:
                        if entry.retire or self._pool.closed:
                            conn.close()
                            self._pool.entries.remove(entry)
                        else:
                            entry.busy = False
            else:
                conn.close()

    def close(self) -> None:
        """Close idle handles and retire active ones when their leases end."""
        self._pool.close_all()

    def reopen(self) -> None:
        """Allow later leases to reuse handles again."""
        with self._pool.lock:
            self._pool.closed = False

    @staticmethod
    def close_all() -> None:
        """Release handles of all live databases (used at test teardown)."""
        for database in tuple(_DATABASES):
            database.close()
            database.reopen()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        lock = _write_lock(self.path)
        if not lock.acquire(timeout=_TX_TIMEOUT_SECONDS):
            raise sqlite3.OperationalError("database is locked")
        try:
            with self.connect() as conn:
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    yield conn
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
        finally:
            lock.release()

    def migrate(self) -> list[str]:
        """Apply the pending updates in one transaction: the database ends up to date, or exactly as it was.

        A database that was already in use is copied first, beside itself."""
        with self.tx() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)")
            existing = {row[0] for row in conn.execute("SELECT version FROM schema_version")}
            numbered = [(path.stem.split("_", 1)[0], path) for path in sorted(self.settings.migrations_dir.glob("*.sql"))]
            pending = [(int(prefix), path) for prefix, path in numbered if prefix.isdigit() and int(prefix) not in existing]
            copy = self._copy_before_update(max(existing)) if existing and pending else None
            step = ""
            try:
                for version, path in pending:
                    step = path.name
                    for statement in _statements(path.read_text(encoding="utf-8")):
                        conn.execute(statement)
                    conn.execute(
                        "INSERT INTO schema_version(version,name,applied_at) VALUES(?,?,?)",
                        (version, path.name, utcnow()),
                    )
                step = "saving the changes"
                conn.commit()  # here and not in tx(): a full disk is seen now, and the person must be told the same
            except sqlite3.Error as error:
                raise RuntimeError(f"The database could not be updated: {step} failed ({error}). Nothing was changed."
                                   + (f" A copy from before the update is in {copy}" if copy else "")) from error
        return [path.name for _, path in pending]

    def _copy_before_update(self, version: int) -> Path:
        """Save the database as it is now; a later update from the same version replaces the copy."""
        copy = self.path.with_name(f"{self.path.stem}.before-update-from-{version}.db")
        try:
            # Never on top of the earlier copy: it may be damaged, and backup() waits for ever if another program has it locked.
            for suffix in ("-journal", "-wal", "-shm", ""):
                copy.with_name(copy.name + suffix).unlink(missing_ok=True)
            with self.connect() as source, closing(sqlite3.connect(copy)) as target:
                source.backup(target)
        except (OSError, sqlite3.Error) as error:
            with suppress(OSError):
                copy.unlink(missing_ok=True)  # half a copy is no copy
            raise RuntimeError(f"The database was not updated: its copy could not be saved in {copy} ({error}). Nothing was "
                               "changed. If that file is already there, close the program that has it open, or move it to "
                               "another folder, and start again.") from error
        return copy

    def schema_version(self) -> int:
        with self.connect() as conn:
            try:
                row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
                return int(row["v"] or 0)
            except sqlite3.OperationalError:
                return 0

    def log_event(self, run_id: str, event_type: str, payload: dict[str, Any] | None = None) -> int | None:
        data = payload or {}
        with self.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO run_events(run_id,ts,event_type,payload_json) VALUES(?,?,?,?)",
                (run_id, utcnow(), event_type, json.dumps(data, ensure_ascii=False)),
            )
            event_id = cursor.lastrowid
            conn.commit()
        for listener in tuple(self.event_listeners):
            try:
                listener(run_id, event_type, data, event_id)
            except Exception:
                pass
        return event_id
