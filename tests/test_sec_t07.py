# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T07: a passing Windows failure to decrypt the GUI token neither answers 401 until restart nor replaces the token.

DPAPI is a fake that raises chosen errors. Every path is a temporary one: the user's own token file is never read or
written.
"""
from __future__ import annotations

import base64
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from multiagent.gui import token as token_module
from multiagent.gui.security import require_token
from multiagent.gui.token import TokenFileError, ensure_token, read_token

CLEAR = "clear-token-for-the-sec-t07-tests-0123456789"
NTE_BAD_KEY_STATE = 0x8009000B


def winerror(code: int, text: str = "failure") -> OSError:
    """An OSError as ``ctypes.WinError`` builds it: errno None, ``winerror`` set (signed on Windows for NTE codes)."""
    signed = code - (1 << 32) if code >= (1 << 31) else code
    error = OSError(None, text, None, signed)
    if getattr(error, "winerror", None) is None:  # POSIX ignores the winerror argument: carry the code as errno instead
        error = OSError(code, text)
    return error


class ScriptedDpapi:
    """Reversible stand-in. ``failures`` is a list of exceptions raised by the first unprotect calls, in order."""

    def __init__(self, failures=()):
        self.failures = list(failures)
        self.unprotects = 0

    def protect(self, data: bytes, entropy: bytes, flags: int) -> bytes:
        return b"me|" + bytes(byte ^ 0x5A for byte in data)

    def unprotect(self, blob: bytes, entropy: bytes, flags: int) -> bytes:
        self.unprotects += 1
        if self.failures:
            raise self.failures.pop(0)
        return bytes(byte ^ 0x5A for byte in blob[3:])


@pytest.fixture
def make_dpapi(monkeypatch):
    def install(failures=()):
        fake = ScriptedDpapi(failures)
        monkeypatch.setattr(token_module, "_dpapi", lambda: fake)
        return fake

    monkeypatch.setattr(token_module, "TRANSIENT_PAUSE_SECONDS", 0)
    return install


def sealed_file(path: Path, value: str = CLEAR) -> str:
    blob = ScriptedDpapi().protect(value.encode("ascii"), b"", 0)
    line = token_module.SEALED_PREFIX + base64.b64encode(blob).decode("ascii")
    path.write_text(line + "\n", encoding="ascii")
    return line


def names(folder: Path) -> list[str]:
    return sorted(item.name for item in folder.iterdir())


def test_transient_dpapi_failure_is_not_cached(tmp_path, make_dpapi):
    path = tmp_path / "gui-token"
    sealed_file(path)
    fake = make_dpapi([winerror(5, "Access is denied")])
    assert read_token(path) is None
    assert read_token(path) == CLEAR
    assert fake.unprotects == 2


def test_the_next_request_answers_200_after_a_transient_failure(tmp_path, make_dpapi):
    path = tmp_path / "gui-token"
    sealed_file(path)
    make_dpapi([winerror(5, "Access is denied")])
    app = FastAPI()
    app.state.gui_token_file = path

    @app.get("/probe", dependencies=[Depends(require_token)])
    def answer():
        return {"ok": True}

    client = TestClient(app)
    headers = {"Authorization": f"Bearer {CLEAR}"}
    assert client.get("/probe", headers=headers).status_code == 401
    assert client.get("/probe", headers=headers).status_code == 200


@pytest.mark.parametrize("failure", [winerror(13), winerror(0x80090005), winerror(NTE_BAD_KEY_STATE),
                                     winerror(NTE_BAD_KEY_STATE - (1 << 32))])
def test_foreign_blob_still_cached(tmp_path, make_dpapi, failure):
    path = tmp_path / "gui-token"
    sealed_file(path)
    fake = make_dpapi([failure])
    assert read_token(path) is None
    assert read_token(path) is None
    assert fake.unprotects == 1


def test_ensure_token_retries_transient_and_keeps_file(tmp_path, make_dpapi):
    path = tmp_path / "gui-token"
    line = sealed_file(path)
    fake = make_dpapi([winerror(5), winerror(1117)])
    assert ensure_token(path) == CLEAR
    assert fake.unprotects == 3
    assert names(tmp_path) == ["gui-token"]
    assert path.read_text(encoding="ascii").strip() == line


def test_ensure_token_persistent_transient_raises_and_keeps_file(tmp_path, make_dpapi):
    path = tmp_path / "gui-token"
    line = sealed_file(path)
    fake = make_dpapi([winerror(5)] * 10)
    with pytest.raises(TokenFileError, match="could not decrypt the GUI token right now"):
        ensure_token(path)
    assert fake.unprotects == 3
    assert names(tmp_path) == ["gui-token"]
    assert path.read_text(encoding="ascii").strip() == line


def test_ensure_token_foreign_blob_moves_aside(tmp_path, make_dpapi, capsys):
    path = tmp_path / "gui-token"
    line = sealed_file(path)
    fake = make_dpapi([winerror(13, "The data is invalid")])
    new = ensure_token(path)
    assert new != CLEAR and read_token(path) == new
    assert fake.unprotects == 2
    assert (tmp_path / ("gui-token" + token_module.UNREADABLE_SUFFIX)).read_text(encoding="ascii").strip() == line
    assert "could not be decrypted" in capsys.readouterr().err


def test_mkdir_failure_is_token_file_error(tmp_path, make_dpapi):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder", encoding="ascii")
    path = blocker / "sub" / "gui-token"
    make_dpapi()
    with pytest.raises(TokenFileError) as caught:
        ensure_token(path)
    assert str(path.parent) in str(caught.value)


def test_mkdir_failure_never_leaks_a_raw_oserror(tmp_path, make_dpapi, monkeypatch):
    make_dpapi()

    def refuse(self, *args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "mkdir", refuse)
    with pytest.raises(TokenFileError):
        ensure_token(tmp_path / "new" / "gui-token")
