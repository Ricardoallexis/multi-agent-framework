# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T86: the command line writes the files a person names whole or not at all, and a busy database says so.

The disk that fills up is the one of SEC-T23; the database is a real one that another connection holds."""
from __future__ import annotations

import base64
import errno
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent import cli
from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.db import database
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from tests.test_file_tools import full_disk
from tests.test_gui9_launch import needs_node, run_node

GENERAL = Path(__file__).resolve().parents[1] / "examples" / "bundles" / "general"
RUN = {"workflow_id": "ask_once", "project_name": "Busy", "inputs": {"task": "Explain the idea."}}
NEW = "what the program\nbrings"

# Each command that writes a file the person names, and the bytes it must leave there.
REPLACES = {
    "artifact": (["artifact", "get", "report://a", "--output"], NEW.encode()),
    "human-next": (["human-next", "run-1", "--out"], NEW.replace("\n", os.linesep).encode()),
}
CREATES = {
    "run-document": (["run-document", "run-1", "--output"], NEW.encode()),
    "office export": (["office", "export", "demo", "--output"], NEW.encode()),
}
COMMANDS = REPLACES | CREATES


@pytest.fixture
def server(monkeypatch):
    """The answers of a server that is not there: only the writing is under test."""
    answer = {"content": NEW, "encoding": "utf-8", "offset": 0, "size": len(NEW), "eof": True, "prompt": NEW, "manifest": {},
              "warnings": [], "filename": "demo.zip", "zip_base64": base64.b64encode(NEW.encode()).decode()}
    monkeypatch.setattr(cli, "_api_json", lambda *args, **kwargs: answer)
    monkeypatch.setattr(cli, "_api_response", lambda *args, **kwargs: SimpleNamespace(status_code=200, text=NEW))
    return answer


def run(capsys, command: str, target) -> tuple[int, str]:
    """The exit code and what the person reads as an error."""
    code = 0
    try:
        cli.main([*COMMANDS[command][0], str(target)])
    except SystemExit as exc:
        code = exc.code
    return code, capsys.readouterr().err


# -------- the files --------

@pytest.mark.parametrize("command", COMMANDS)
def test_a_full_disk_leaves_the_folder_as_it_was_and_says_which_file(server, tmp_path, monkeypatch, capsys, command):
    folder = tmp_path.resolve()
    target = folder / "answer.txt"
    before = [target.name] if command in REPLACES else []
    if before:
        target.write_bytes(b"what the person had")
    with monkeypatch.context() as patch:
        full_disk(patch, folder)
        code, error = run(capsys, command, target)
    assert [path.name for path in folder.iterdir()] == before                # no half file and no temporary one
    assert not before or target.read_bytes() == b"what the person had"
    assert code == 1 and error.startswith("ERROR: ") and error.count("\n") == 1
    assert str(target) in error and "No space left on device" in error and ".maf-write-" not in error

    assert run(capsys, command, target) == (0, "")                           # with room again the same command works
    assert target.read_bytes() == COMMANDS[command][1]


@pytest.mark.parametrize("command", COMMANDS)
def test_a_folder_that_does_not_exist_is_one_clear_line(server, tmp_path, capsys, command):
    target = tmp_path / "missing" / "answer.txt"
    code, error = run(capsys, command, target)
    assert code == 1 and error.startswith("ERROR: ") and error.count("\n") == 1
    assert str(target) in error and ".maf-write-" not in error


@pytest.mark.parametrize("command", CREATES)
def test_a_command_that_never_overwrites_still_refuses_a_file_that_exists(server, tmp_path, capsys, command):
    target = tmp_path / "answer.txt"
    target.write_bytes(b"what the person had")
    code, error = run(capsys, command, target)
    assert code == 1 and "already exists" in error and str(target) in error
    assert target.read_bytes() == b"what the person had" and len(list(tmp_path.iterdir())) == 1


def test_an_export_that_arrives_damaged_leaves_no_file(server, tmp_path, capsys):
    server["zip_base64"] = "not base64!"
    code, error = run(capsys, "office export", tmp_path / "demo.zip")
    assert code == 1 and error.startswith("ERROR: ") and not list(tmp_path.iterdir())


@pytest.mark.parametrize("command", COMMANDS if os.name == "nt" else REPLACES)     # elsewhere a device "already exists"
def test_a_device_is_written_and_never_replaced(server, monkeypatch, capsys, command):
    replaced = []
    monkeypatch.setattr(os, "replace", lambda *paths: replaced.append(paths))
    assert run(capsys, command, os.devnull) == (0, "")
    assert not replaced and not os.path.isfile(os.devnull)


@pytest.mark.skipif(os.name != "nt", reason="the named pipes of Windows")
def test_a_named_pipe_gets_the_bytes_in_its_only_connection(server, capsys):
    import _winapi
    name, got = rf"\\.\pipe\maf-orq-t86-{os.getpid()}", []
    pipe = _winapi.CreateNamedPipe(name, _winapi.PIPE_ACCESS_INBOUND, _winapi.PIPE_WAIT, 1, 4096, 4096, 0, 0)

    def read():
        try:
            _winapi.ConnectNamedPipe(pipe, overlapped=False)
            got.append(_winapi.ReadFile(pipe, 4096)[0])
        except OSError as exc:
            got.append(exc)
        finally:
            _winapi.CloseHandle(pipe)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    assert run(capsys, "artifact", name) == (0, "")
    reader.join(10)
    assert got == [NEW.encode()]


@pytest.mark.skipif(not os.access("/dev/shm", os.W_OK), reason="there is no /dev/shm here")
def test_a_file_kept_in_memory_is_a_file_like_any_other(server, monkeypatch, capsys):
    with tempfile.TemporaryDirectory(dir="/dev/shm") as folder:
        target = Path(folder) / "answer.txt"
        target.write_bytes(b"what the person had")
        with monkeypatch.context() as patch:
            full_disk(patch, Path(folder))
            assert run(capsys, "artifact", target)[0] == 1
        assert target.read_bytes() == b"what the person had"


@pytest.mark.parametrize("command", COMMANDS)
def test_a_drive_that_keeps_no_permissions_gets_the_file_all_the_same(server, tmp_path, monkeypatch, capsys, command):
    """Some shared drives show the same permissions for every file and refuse every change, also to those same ones."""
    def refused(*args, **kwargs):
        raise PermissionError(errno.EPERM, "Operation not permitted")
    target = tmp_path / "answer.txt"
    usual = os.umask(0o077)                        # every file comes out with the same ones, also one that is new
    try:
        if command in REPLACES:
            target.write_bytes(b"what the person had")
        monkeypatch.setattr(os, "chmod", refused)
        assert run(capsys, command, target) == (0, "")
    finally:
        os.umask(usual)
    assert target.read_bytes() == COMMANDS[command][1]


@pytest.mark.skipif(os.name == "nt", reason="Windows has no /dev/stdout")
def test_the_standard_output_gets_the_bytes_and_then_the_message(tmp_path):
    script = ("import sys\nfrom multiagent import cli\n"
              f"cli._api_json = lambda *args, **kwargs: {dict(content='data', encoding='utf-8', offset=0, size=4, eof=True)!r}\n"
              "cli.main(['artifact', 'get', 'report://a', '--output', '/dev/stdout'])\n")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parents[1])}
    expected = b"data4 bytes from offset 0 of 4 written to /dev/stdout\n"
    piped = subprocess.run([sys.executable, "-c", script], env=env, stdout=subprocess.PIPE, timeout=60)
    assert piped.returncode == 0 and piped.stdout == expected
    kept = tmp_path / "kept.txt"
    with kept.open("ab") as output:                # a redirection: the shell goes on writing in this same file
        assert subprocess.run([sys.executable, "-c", script], env=env, stdout=output, timeout=60).returncode == 0
    assert kept.read_bytes() == expected


@pytest.mark.parametrize("command", REPLACES)
def test_a_link_stays_a_link_and_its_file_gets_the_bytes(server, tmp_path, capsys, command):
    (tmp_path / "real").mkdir()
    link = tmp_path / "link.txt"
    try:
        os.symlink(tmp_path / "real" / "answer.txt", link)
    except (OSError, NotImplementedError):
        pytest.skip("this Windows does not let this user make links")
    for _ in range(2):                             # first the link points to nothing yet, then to a file
        assert run(capsys, command, link) == (0, "")
        assert link.is_symlink() and not (tmp_path / "real" / "answer.txt").is_symlink()
        assert (tmp_path / "real" / "answer.txt").read_bytes() == COMMANDS[command][1]
        (tmp_path / "real" / "answer.txt").write_bytes(b"old")


# -------- the busy database --------

@pytest.fixture
def env(tmp_path, monkeypatch):
    """The program with a database that gives up at once instead of after 30 seconds."""
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True, gemini_api_key="",
                        openai_api_key="", openai_enabled=False, gui_token_file=tmp_path / "gui-token")
    connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *args, **kwargs: connect(*args, **{**kwargs, "timeout": 0.05}))
    monkeypatch.setattr(database, "_TX_TIMEOUT_SECONDS", 0.05)
    services = ApplicationServices.create(settings, bundles={"general": GENERAL}, dry_run=True)
    headers = {"Authorization": f"Bearer {ensure_token(settings.gui_token_file)}"}
    with TestClient(create_app(services=services), base_url="http://localhost", raise_server_exceptions=False) as client:
        yield SimpleNamespace(client=client, services=services, db=services.system.db, headers=headers)
    services.runs.close()


def busy(response) -> None:
    assert response.status_code == 503, response.text
    assert int(response.headers["Retry-After"]) > 0
    detail = response.json()["detail"]
    assert set(detail) == {"code", "message", "details"} and detail["code"] == "database_busy" and detail["details"] == {}
    assert "busy" in detail["message"] and "again" in detail["message"] and "locked" not in detail["message"]


@pytest.mark.parametrize("path", ["/api/v1/runs", "/gui/api/runs"])
def test_a_database_that_another_program_holds_is_busy_and_not_an_error_of_the_program(env, path):
    env.db.close()                                 # SQLite gives the whole file to one connection only when nobody has it
    env.db.reopen()
    holder = sqlite3.connect(env.db.path, isolation_level=None)
    try:
        holder.execute("PRAGMA locking_mode=EXCLUSIVE")
        holder.execute("BEGIN EXCLUSIVE")
        busy(env.client.get(path, headers=env.headers))
    finally:
        holder.close()
    assert env.client.get(path, headers=env.headers).status_code == 200


def test_the_command_line_waits_long_enough_to_hear_that_the_database_is_busy():
    """A write can wait for the other writers of the program and then, in SQLite, for another program."""
    with cli.api_client() as client:
        assert client.timeout.read > database._TX_TIMEOUT_SECONDS + 30 and client.timeout.connect <= 30


@pytest.mark.parametrize("path", ["/api/v1/runs", "/gui/api/runs"])
@pytest.mark.parametrize("who", ["another program", "this program"])
def test_a_write_that_finds_the_database_busy_did_not_happen_and_works_later(env, path, who):
    run_id = env.client.post("/api/v1/runs", json=RUN).json()["id"]
    cancel, status = f"{path}/{run_id}/cancel", lambda: env.client.get(f"/api/v1/runs/{run_id}").json()["status"]
    holder = sqlite3.connect(env.db.path, isolation_level=None)
    lock = database._write_lock(env.db.path)       # inside one program the writers wait for each other here
    try:
        if who == "another program":
            holder.execute("BEGIN IMMEDIATE")
        else:
            assert lock.acquire(timeout=5)
        busy(env.client.post(cancel, json={}, headers=env.headers))
    finally:
        holder.close()
        if lock.locked():
            lock.release()
    assert status() == "queued"
    assert env.client.post(cancel, json={}, headers=env.headers).status_code == 200 and status() == "cancelled"


@pytest.mark.parametrize("path", ["/api/v1/runs", "/gui/api/runs"])
@pytest.mark.parametrize("code,status", [
    (sqlite3.SQLITE_BUSY, 503), (sqlite3.SQLITE_LOCKED, 503), (sqlite3.SQLITE_BUSY_SNAPSHOT, 503),
    (sqlite3.SQLITE_LOCKED_SHAREDCACHE, 503), (sqlite3.SQLITE_ERROR, 500), (sqlite3.SQLITE_FULL, 500), (None, 500)])
def test_only_a_busy_database_is_told_apart_and_the_text_of_the_others_is_never_sent(env, monkeypatch, path, code, status):
    error = sqlite3.OperationalError("no such table: private_table")
    if code is not None:
        error.sqlite_errorcode = code

    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(env.db, "connect", fail)
    response = env.client.get(path, headers=env.headers)
    assert response.status_code == status and "private_table" not in response.text
    if status == 503:
        busy(response)


@needs_node
@pytest.mark.parametrize("language,words", [("en", ("database is busy", "try again")),
                                            ("es", ("base de datos está ocupada", "inténtalo de nuevo"))])
def test_the_page_says_it_in_the_language_of_the_person(language, words):
    out = run_node(f"""
      const ui = await import({json.dumps((STATIC_DIR / "js" / "i18n.js").as_uri())});
      const texts = await import({json.dumps((STATIC_DIR / "js" / "text.js").as_uri())});
      ui.setLanguage({json.dumps(language)});
      const error = {{ status: 503, code: "database_busy", message: "server text", details: {{}} }};
      console.log(JSON.stringify({{ line: texts.errorText(error), parts: texts.errorParts(error) }}));
    """)
    assert all(word in out["line"] for word in words) and "server text" not in out["line"] and "database_busy" not in out["line"]
    assert out["parts"] == {"text": out["line"], "detail": ""}


@needs_node
@pytest.mark.parametrize("language,words", [("en", "database is busy"), ("es", "base de datos está ocupada")])
def test_a_screen_that_shows_the_words_of_the_server_says_it_in_that_language_too(language, words):
    """Plans, pending items and others show ``error.message`` as it comes."""
    out = run_node(f"""
      const ui = await import({json.dumps((STATIC_DIR / "js" / "i18n.js").as_uri())});
      const api = await import({json.dumps((STATIC_DIR / "js" / "api.js").as_uri())});
      ui.setLanguage({json.dumps(language)});
      const said = [];
      for (const code of ["database_busy", "invalid_state"]) {{
        globalThis.fetch = async () => ({{ ok: false, status: 503, json: async () => ({{ detail: {{ code, message: "server text", details: {{}} }} }}) }});
        try {{ await api.apiGet("/gui/api/plans", "token"); }} catch (error) {{ said.push([error.code, error.status, error.message]); }}
      }}
      console.log(JSON.stringify(said));
    """)
    assert out[0][:2] == ["database_busy", 503] and words in out[0][2]
    assert out[1] == ["invalid_state", 503, "server text"]
