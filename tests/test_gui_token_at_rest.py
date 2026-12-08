# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T06: the GUI token at rest.

On Windows the token file holds the token sealed with DPAPI for the current user (``maf-dpapi-v1:<base64>``);
elsewhere it stays in clear text with mode 0600. Most tests use a reversible stand-in for DPAPI, so they run on
every system; the ``nt`` tests use the real DPAPI and the ``posix`` tests the real file modes. Every path is a
temporary one: the user's own token file is never read or written.
"""
from __future__ import annotations

import base64
import os
import stat
import threading
import time
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from multiagent.gui import token as token_module
from multiagent.gui.__main__ import main as gui_main
from multiagent.gui.__main__ import run as gui_run
from multiagent.gui.security import require_token
from multiagent.gui.token import TokenLocationError, check_token_location, ensure_token, read_token

CLEAR = "clear-token-for-the-at-rest-tests-0123456789"   # a valid clear-text token, as older files hold


class FakeDpapi:
    """A reversible stand-in for DPAPI that records its calls; a blob sealed for another user never opens."""

    def __init__(self, user: str = "me"):
        self.user = user
        self.protect_flags: list[int] = []
        self.unprotect_flags: list[int] = []

    def _header(self, entropy: bytes) -> bytes:
        return self.user.encode("ascii") + b"|" + entropy + b"|"

    def protect(self, data: bytes, entropy: bytes, flags: int) -> bytes:
        self.protect_flags.append(flags)
        return self._header(entropy) + bytes(byte ^ 0x5A for byte in data)

    def unprotect(self, blob: bytes, entropy: bytes, flags: int) -> bytes:
        self.unprotect_flags.append(flags)
        if not blob.startswith(self._header(entropy)):
            raise OSError(13, "The data is invalid")   # what DPAPI says for a blob of another user or a damaged one
        return bytes(byte ^ 0x5A for byte in blob[len(self._header(entropy)):])

    @property
    def unprotects(self) -> int:
        return len(self.unprotect_flags)


@pytest.fixture
def dpapi(monkeypatch) -> FakeDpapi:
    fake = FakeDpapi()
    monkeypatch.setattr(token_module, "_dpapi", lambda: fake)
    return fake


@pytest.fixture
def denied_replace(monkeypatch) -> list[tuple[str, str]]:
    """``os.replace`` as on Windows while another process has the file open: always ``PermissionError``."""
    calls: list[tuple[str, str]] = []

    def deny(source, target):
        calls.append((Path(source).name, Path(target).name))
        raise PermissionError(13, "The process cannot access the file because it is being used by another process")

    monkeypatch.setattr(token_module, "REPLACE_PAUSE_SECONDS", 0)
    monkeypatch.setattr(os, "replace", deny)
    return calls


@pytest.fixture
def launcher_env(tmp_path, monkeypatch):
    """What ``gui_run`` needs up to the server: a private home, a local folder and no real server or port check."""
    import multiagent.cli
    import uvicorn

    home = tmp_path / "home"
    home.mkdir()
    started: list = []
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(uvicorn.Server, "run", lambda self: started.append(self.config.app))
    monkeypatch.setattr(multiagent.cli, "_check_port_free", lambda host, port: None)
    for name, value in (("APP_HOST", "127.0.0.1"), ("LOCAL_DIR", str(tmp_path / "local")), ("WORKER_ENABLED", "false"),
                        ("GUI_TOKEN_FILE", str(home / ".multiagent" / "gui-token")), ("MOCK_MODE", "true"),
                        ("GEMINI_API_KEY", ""), ("OPENAI_API_KEY", "")):
        monkeypatch.setenv(name, value)   # the launcher writes MOCK_MODE: monkeypatch puts it back
    monkeypatch.delenv("GUI_TOKEN_OUTSIDE_HOME", raising=False)
    return type("LauncherEnv", (), dict(home=home, token_file=home / ".multiagent" / "gui-token", started=started))


def sealed_line(sealer: FakeDpapi, value: str) -> str:
    blob = sealer.protect(value.encode("ascii"), token_module.ENTROPY, token_module.DPAPI_FLAGS)
    return token_module.SEALED_PREFIX + base64.b64encode(blob).decode("ascii")


def probe(path: Path) -> TestClient:
    """A minimal app behind the GUI's own token check, which reads the token file on every request."""
    app = FastAPI()
    app.state.gui_token_file = path

    @app.get("/probe", dependencies=[Depends(require_token)])
    def answer():
        return {"ok": True}

    return TestClient(app)


def status(client: TestClient, value: str) -> int:
    return client.get("/probe", headers={"Authorization": f"Bearer {value}"}).status_code


def names(folder: Path) -> list[str]:
    return sorted(item.name for item in folder.iterdir())


# ---------------------------------------------------------------- migration, with the stand-in (every system)
def test_a_clear_text_file_is_sealed_with_the_same_value(tmp_path, dpapi, capsys):
    path = tmp_path / "gui-token"
    path.write_text(CLEAR + "\n", encoding="ascii")
    assert ensure_token(path) == CLEAR
    stored = path.read_text(encoding="ascii")
    assert stored.startswith(token_module.SEALED_PREFIX) and stored.endswith("\n") and stored.count("\n") == 1
    assert CLEAR not in stored and CLEAR.encode() not in path.read_bytes()
    assert read_token(path) == CLEAR and ensure_token(path) == CLEAR
    assert path.read_text(encoding="ascii") == stored   # a readable sealed file is used as it is, never rewritten
    assert names(tmp_path) == ["gui-token"] and capsys.readouterr().err == ""


def test_a_client_with_the_token_from_before_keeps_working_after_the_migration(tmp_path, dpapi):
    path = tmp_path / "gui-token"
    path.write_text(CLEAR + "\n", encoding="ascii")
    with probe(path) as client:
        assert status(client, CLEAR) == 200
        ensure_token(path)
        assert path.read_text(encoding="ascii").startswith(token_module.SEALED_PREFIX)
        assert status(client, CLEAR) == 200 and status(client, CLEAR + "x") == 401


def test_a_sealed_file_that_does_not_open_is_kept_aside_and_replaced(tmp_path, dpapi, capsys):
    path = tmp_path / "gui-token"
    kept = tmp_path / "gui-token.unreadable"
    old_line = sealed_line(FakeDpapi("another-windows-user"), CLEAR) + "\n"
    path.write_text(old_line, encoding="ascii")
    kept.write_text("an older unreadable file\n", encoding="ascii")   # replaced by the newer one
    with probe(path) as client:
        assert read_token(path) is None and status(client, CLEAR) == 401
        fresh = ensure_token(path)
        assert fresh != CLEAR and len(fresh) >= token_module.MIN_TOKEN_LENGTH
        assert kept.read_text(encoding="ascii") == old_line
        assert path.read_text(encoding="ascii").startswith(token_module.SEALED_PREFIX) and read_token(path) == fresh
        assert status(client, CLEAR) == 401 and status(client, fresh) == 200
    assert capsys.readouterr().err == (
        f"The GUI token in {path} could not be decrypted (made by another Windows user, or damaged). "
        f"A new token was created and the old file was kept as {kept}. "
        "Open GUI tabs must be opened again from the new link.\n")
    assert names(tmp_path) == ["gui-token", "gui-token.unreadable"]


@pytest.mark.parametrize("content", [None, "short\n", "has a space in it, so it is not a token\n", "\n"])
def test_a_missing_or_malformed_clear_file_gets_a_new_token_as_before(tmp_path, dpapi, capsys, content):
    path = tmp_path / "sub" / "gui-token"
    if content is not None:
        path.parent.mkdir()
        path.write_text(content, encoding="ascii")
    fresh = ensure_token(path)
    assert len(fresh) >= token_module.MIN_TOKEN_LENGTH and fresh not in (content or "")
    assert path.read_text(encoding="ascii").startswith(token_module.SEALED_PREFIX) and read_token(path) == fresh
    assert names(path.parent) == ["gui-token"] and capsys.readouterr().err == ""


def test_a_sealed_file_where_there_is_no_dpapi_is_kept_aside(tmp_path, monkeypatch, capsys):
    """Sealed on Windows, read on another system: it cannot open there, so a clear-text token replaces it."""
    path = tmp_path / "gui-token"
    path.write_text(sealed_line(FakeDpapi(), CLEAR) + "\n", encoding="ascii")
    monkeypatch.setattr(token_module, "_dpapi", lambda: None)
    assert read_token(path) is None
    fresh = ensure_token(path)
    assert path.read_text(encoding="ascii") == fresh + "\n" and read_token(path) == fresh
    assert (tmp_path / "gui-token.unreadable").exists() and "could not be decrypted" in capsys.readouterr().err


def test_read_token_never_writes(tmp_path, dpapi):
    clear = tmp_path / "clear"
    clear.write_text(CLEAR + "\n", encoding="ascii")
    other = tmp_path / "other"
    other.write_text(sealed_line(FakeDpapi("another-windows-user"), CLEAR) + "\n", encoding="ascii")
    before = {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in (clear, other)}
    assert read_token(clear) == CLEAR and read_token(other) is None and read_token(tmp_path / "missing") is None
    assert {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in (clear, other)} == before
    assert names(tmp_path) == ["clear", "other"] and dpapi.protect_flags == []


# ---------------------------------------------------------------- one unsealing per change of the file
def test_the_token_is_unsealed_once_per_change_of_the_file(tmp_path, dpapi):
    path = tmp_path / "gui-token"
    first = ensure_token(path)
    assert dpapi.unprotects == 0
    assert read_token(path) == first and read_token(path) == first and dpapi.unprotects == 1
    with probe(path) as client:   # the check on every request reads the file but does not unseal it again
        assert [status(client, first) for _ in range(3)] == [200, 200, 200] and dpapi.unprotects == 1
    second = "second-token-for-the-at-rest-tests-01234567"
    path.write_text(sealed_line(dpapi, second) + "\n", encoding="ascii")
    assert read_token(path) == second and read_token(path) == second and dpapi.unprotects == 2


def test_an_in_place_rewrite_with_the_same_size_and_time_is_still_seen(tmp_path, dpapi):
    """NTFS times move in steps of about 15.6 ms: an in-place rewrite can keep the size, time and file id."""
    path = tmp_path / "gui-token"
    path.write_text(sealed_line(dpapi, CLEAR) + "\n", encoding="ascii")
    assert read_token(path) == CLEAR
    before = path.stat()
    other = CLEAR[::-1]
    with open(path, "r+", encoding="ascii") as handle:   # same file, same length
        handle.write(sealed_line(dpapi, other) + "\n")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns, after.st_ino) == (before.st_size, before.st_mtime_ns, before.st_ino)
    assert read_token(path) == other


def test_requests_that_arrive_together_unseal_a_change_of_the_file_once(tmp_path, dpapi, monkeypatch):
    """The token check runs in a thread pool: requests that read the same change of the file at once unseal it once."""
    path = tmp_path / "gui-token"
    path.write_text(sealed_line(dpapi, CLEAR) + "\n", encoding="ascii")
    unprotect = dpapi.unprotect

    def slow(blob, entropy, flags):   # every reader reaches the cache before the first one has stored the token
        time.sleep(0.05)
        return unprotect(blob, entropy, flags)

    monkeypatch.setattr(dpapi, "unprotect", slow)
    together = threading.Barrier(8)
    seen: list = []

    def reader():
        together.wait()
        seen.append(read_token(path))

    threads = [threading.Thread(target=reader) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert seen == [CLEAR] * 8 and dpapi.unprotects == 1


def test_dpapi_is_asked_for_this_user_only_and_never_shows_a_prompt(tmp_path, dpapi):
    path = tmp_path / "gui-token"
    value = ensure_token(path)
    assert read_token(path) == value
    assert token_module.CRYPTPROTECT_LOCAL_MACHINE == 0x4 and token_module.CRYPTPROTECT_UI_FORBIDDEN == 0x1
    assert dpapi.protect_flags == [token_module.CRYPTPROTECT_UI_FORBIDDEN]
    assert dpapi.unprotect_flags == [token_module.CRYPTPROTECT_UI_FORBIDDEN]
    assert all(not flags & 0x4 for flags in dpapi.protect_flags + dpapi.unprotect_flags)


def test_outside_the_home_folder_the_option_still_gets_a_sealed_file(tmp_path, monkeypatch, dpapi, launcher_env):
    outside = tmp_path / "shared" / "gui-token"
    with pytest.raises(TokenLocationError, match="outside your home folder"):
        check_token_location(outside)   # without the option: refused, as before
    monkeypatch.setenv("GUI_TOKEN_FILE", str(outside))
    monkeypatch.setenv("GUI_TOKEN_OUTSIDE_HOME", "true")
    assert gui_run(port=8123, no_browser=True) == "no_browser" and len(launcher_env.started) == 1
    stored = outside.read_text(encoding="ascii")
    assert stored.startswith(token_module.SEALED_PREFIX) and read_token(outside) not in (None, "")
    assert read_token(outside) not in stored


# ---------------------------------------------------------------- a file another program holds open
def test_a_busy_clear_text_file_stays_in_clear_text_and_keeps_working(tmp_path, dpapi, denied_replace, capsys):
    path = tmp_path / "gui-token"
    path.write_text(CLEAR + "\n", encoding="ascii")
    before = path.read_bytes()
    assert ensure_token(path) == CLEAR
    assert path.read_bytes() == before and names(tmp_path) == ["gui-token"]   # no temporary file is left
    assert len(denied_replace) == token_module.REPLACE_ATTEMPTS
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and f"The GUI token in {path} is still in clear text" in err and "next start" in err
    with probe(path) as client:
        assert status(client, CLEAR) == 200


def test_a_busy_unreadable_file_stops_the_start_and_is_left_as_it_was(tmp_path, dpapi, denied_replace, capsys):
    path = tmp_path / "gui-token"
    path.write_text(sealed_line(FakeDpapi("another-windows-user"), CLEAR) + "\n", encoding="ascii")
    before = path.read_bytes()
    with pytest.raises(token_module.TokenFileError, match="Close the other GUI windows and start again"):
        ensure_token(path)
    assert path.read_bytes() == before and names(tmp_path) == ["gui-token"]
    assert capsys.readouterr().err == ""


def test_a_new_token_that_cannot_be_written_stops_the_start(tmp_path, dpapi, denied_replace):
    path = tmp_path / "gui-token"
    with pytest.raises(token_module.TokenFileError, match="Close the other GUI windows and start again"):
        ensure_token(path)
    assert names(tmp_path) == []   # no token file, so no start with a token that is not on disk


def test_a_temporary_file_held_for_a_moment_is_still_removed(tmp_path, dpapi, denied_replace, monkeypatch):
    """An antivirus may hold the new temporary file for a moment: removing it is retried, as ``os.replace`` is."""
    path = tmp_path / "gui-token"
    path.write_text(CLEAR + "\n", encoding="ascii")
    unlink = os.unlink
    refused: list[str] = []

    def busy_for_a_moment(name, *args, **kwargs):
        if str(name).endswith(".tmp") and len(refused) < 2:
            refused.append(Path(name).name)
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return unlink(name, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", busy_for_a_moment)
    assert ensure_token(path) == CLEAR and path.read_text(encoding="ascii") == CLEAR + "\n"
    assert len(refused) == 2 and names(tmp_path) == ["gui-token"]   # no temporary file is left


def test_when_dpapi_refuses_to_seal_the_token_stays_usable_in_clear_text(tmp_path, dpapi, monkeypatch, capsys):
    def refuse(data, entropy, flags):
        raise OSError(5, "Access is denied")

    monkeypatch.setattr(dpapi, "protect", refuse)
    path = tmp_path / "gui-token"
    path.write_text(CLEAR + "\n", encoding="ascii")
    assert ensure_token(path) == CLEAR and path.read_text(encoding="ascii") == CLEAR + "\n"
    assert "still in clear text: Windows DPAPI could not encrypt it" in capsys.readouterr().err
    new = tmp_path / "new-token"
    fresh = ensure_token(new)
    assert new.read_text(encoding="ascii") == fresh + "\n" and read_token(new) == fresh
    assert "will be encrypted at the next start" in capsys.readouterr().err
    assert names(tmp_path) == ["gui-token", "new-token"]


def test_the_launcher_stops_with_the_message_and_does_not_start(dpapi, denied_replace, launcher_env):
    launcher_env.token_file.parent.mkdir(parents=True)
    launcher_env.token_file.write_text(sealed_line(FakeDpapi("another-windows-user"), CLEAR) + "\n", encoding="ascii")
    before = launcher_env.token_file.read_bytes()
    with pytest.raises(SystemExit) as stop:
        gui_main(["--no-browser"])
    assert str(stop.value).startswith("ERROR: ") and "Close the other GUI windows and start again" in str(stop.value)
    assert launcher_env.started == [] and launcher_env.token_file.read_bytes() == before
    assert names(launcher_env.token_file.parent) == ["gui-token"]


# ---------------------------------------------------------------- the real DPAPI (Windows)
@pytest.mark.skipif(os.name != "nt", reason="the real DPAPI is Windows only")
def test_windows_round_trip_with_the_real_dpapi(tmp_path, monkeypatch):
    real = token_module._dpapi()
    assert real is not None
    seen: list[int] = []
    crypt32 = real._crypt32

    class Spy:   # the flags that reach CryptProtectData itself
        def __getattr__(self, name):
            return getattr(crypt32, name)

        def CryptProtectData(self, *args):
            seen.append(args[5])
            return crypt32.CryptProtectData(*args)

    monkeypatch.setattr(real, "_crypt32", Spy())
    path = tmp_path / "gui-token"
    value = ensure_token(path)
    stored = path.read_text(encoding="ascii")
    assert stored.startswith(token_module.SEALED_PREFIX) and value not in stored
    assert value.encode() not in path.read_bytes()
    assert read_token(path) == value and ensure_token(path) == value and path.read_text(encoding="ascii") == stored
    assert seen == [token_module.CRYPTPROTECT_UI_FORBIDDEN]
    path.write_text(value + "\n", encoding="ascii")   # an older clear-text file of this user: same value, sealed
    assert ensure_token(path) == value and path.read_text(encoding="ascii").startswith(token_module.SEALED_PREFIX)
    assert names(tmp_path) == ["gui-token"]


@pytest.mark.skipif(os.name != "nt", reason="the real DPAPI is Windows only")
def test_windows_a_changed_byte_in_the_blob_does_not_open_and_a_new_token_is_made(tmp_path, capsys):
    path = tmp_path / "gui-token"
    old = ensure_token(path)
    blob = bytearray(base64.b64decode(path.read_text(encoding="ascii").strip()[len(token_module.SEALED_PREFIX):]))
    blob[-1] ^= 0x01
    damaged = token_module.SEALED_PREFIX + base64.b64encode(bytes(blob)).decode("ascii") + "\n"
    path.write_text(damaged, encoding="ascii")
    assert read_token(path) is None
    fresh = ensure_token(path)
    assert fresh != old and read_token(path) == fresh
    assert (tmp_path / "gui-token.unreadable").read_text(encoding="ascii") == damaged
    assert "could not be decrypted" in capsys.readouterr().err


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses to replace a file another handle has open")
def test_windows_a_file_open_elsewhere_defers_the_migration_without_an_error(tmp_path, capsys):
    path = tmp_path / "gui-token"
    path.write_text(CLEAR + "\n", encoding="ascii")
    with open(path, "rb"):   # another GUI reading it at that moment
        assert ensure_token(path) == CLEAR
        assert path.read_text(encoding="ascii") == CLEAR + "\n" and read_token(path) == CLEAR
    assert names(tmp_path) == ["gui-token"] and "next start" in capsys.readouterr().err
    assert ensure_token(path) == CLEAR   # the next start seals it
    assert path.read_text(encoding="ascii").startswith(token_module.SEALED_PREFIX) and read_token(path) == CLEAR


# ---------------------------------------------------------------- file modes (POSIX)
@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
def test_posix_keeps_the_token_in_clear_text_with_mode_0600(tmp_path):
    path = tmp_path / "gui-token"
    value = ensure_token(path)
    assert path.read_text(encoding="ascii") == value + "\n"   # no DPAPI here: clear text, as before
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.chmod(0o644)
    assert ensure_token(path) == value and stat.S_IMODE(path.stat().st_mode) == 0o600
