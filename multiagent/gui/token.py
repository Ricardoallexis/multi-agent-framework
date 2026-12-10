# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Local GUI access token.

The token is a random 256-bit URL-safe string kept in a file that only the current user should read.

At rest (SEC-T06). On Windows the file holds one ASCII line ``maf-dpapi-v1:<base64>``: the token sealed with DPAPI
for the current Windows user (``CryptProtectData`` through ``ctypes``, with ``CRYPTPROTECT_UI_FORBIDDEN`` and never
``CRYPTPROTECT_LOCAL_MACHINE``, which would let any account on the computer open it). Another Windows account,
another computer, a backup, or anyone who can only read the file cannot turn it back into the token. DPAPI does not
stop a program that runs as the same user: it can ask DPAPI to open the file, as it can read the browser's memory.
On other systems the file holds the token in clear text with mode 0600, as before.

``os.open`` cannot express a Windows ACL, so the file also relies on the user profile ACL (the profile folder is
private to that user by default); keep the file inside the profile and do not move it to a shared folder.

``read_token`` takes both forms (older files and tests hold clear text) and never writes. It keeps the opened value
in memory until the file changes, so the check on every request (``security.require_token``) asks DPAPI at most once
per change of the file. ``ensure_token``, which only the launcher calls, migrates: a valid clear-text token is sealed
again with the same value, so GUIs that are already open keep working; a sealed file that does not open is kept as
``<name>.unreadable`` and a new token replaces it. Every write goes to a temporary file in the same folder and then
``os.replace``.

The launcher enforces the location: ``check_token_location`` refuses a token file that is not under the user's
home folder (on any system) unless ``gui_token_outside_home`` (environment ``GUI_TOKEN_OUTSIDE_HOME=true``)
is set, which says the owner knows that folder is private to them.
"""
from __future__ import annotations

import base64
import os
import secrets
import stat
import sys
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path

MIN_TOKEN_LENGTH = 22  # 128 bits in base64url
SEALED_PREFIX = "maf-dpapi-v1:"
ENTROPY = b"multiagent.gui-token.v1"  # not a secret: it only keeps this use apart from the user's other DPAPI data
CRYPTPROTECT_UI_FORBIDDEN = 0x1
CRYPTPROTECT_LOCAL_MACHINE = 0x4  # never passed: with it any account on the computer could open the token
DPAPI_FLAGS = CRYPTPROTECT_UI_FORBIDDEN
UNREADABLE_SUFFIX = ".unreadable"
REPLACE_ATTEMPTS = 5  # Windows refuses os.replace while another process has the file open
REPLACE_PAUSE_SECONDS = 0.05
MAX_FILE_BYTES = 4096  # a sealed line is about 330 bytes; anything far longer is not a token file
CACHE_LIMIT = 16
TRANSIENT_ATTEMPTS = 3  # ensure_token asks DPAPI this many times before it gives up on a passing failure
TRANSIENT_PAUSE_SECONDS = 0.2
# Windows codes that say "this blob cannot be opened here" (another account, another computer, damaged data), as
# opposed to a passing failure. Compared as unsigned 32-bit values: ``ERROR_INVALID_DATA``, ``NTE_BAD_DATA`` and
# ``NTE_BAD_KEY_STATE``. Any other error is treated as passing, so an unknown code never costs a good token.
FOREIGN_BLOB_CODES = frozenset({13, 0x80090005, 0x8009000B})


def _valid(value: str) -> bool:
    return len(value) >= MIN_TOKEN_LENGTH and value.isascii() and value.isprintable() and " " not in value


class TokenLocationError(RuntimeError):
    """The configured token file is not in a private place (see ``check_token_location``)."""


class TokenFileError(RuntimeError):
    """A new token could not replace the token file: the launcher stops instead of starting with a token that is not
    on disk, and the file is left as it was."""


class _TransientUnseal(Exception):
    """DPAPI failed in a way that says nothing about the blob (a passing Windows error): not "not yours"."""


def check_token_location(path: Path, *, allow_outside_home: bool = False) -> None:
    """Refuse a token file outside the user's home folder unless the owner opted in.

    Outside the profile the folder's ACL may let other accounts read the token (on Windows ``os.open``
    cannot restrict it), and anyone who reads it can use the GUI API.
    """
    if allow_outside_home:
        return
    try:
        inside = Path(path).resolve().is_relative_to(Path.home().resolve())
    except (OSError, RuntimeError, ValueError):  # no usable home folder: treat as outside
        inside = False
    if not inside:
        raise TokenLocationError(
            f"The GUI token file {path} is outside your home folder, where other users may read it. "
            "Keep it under your home folder, or set GUI_TOKEN_OUTSIDE_HOME=true if that folder is private to you.")


# ---------------------------------------------------------------- DPAPI
class _WindowsDpapi:
    """``CryptProtectData`` and ``CryptUnprotectData`` for the current Windows user, through ``ctypes``."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class DataBlob(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        blob = ctypes.POINTER(DataBlob)
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptProtectData.argtypes = [blob, wintypes.LPCWSTR, blob, ctypes.c_void_p, ctypes.c_void_p,
                                             wintypes.DWORD, blob]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        crypt32.CryptUnprotectData.argtypes = [blob, ctypes.POINTER(wintypes.LPWSTR), blob, ctypes.c_void_p,
                                               ctypes.c_void_p, wintypes.DWORD, blob]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
        kernel32.LocalFree.restype = wintypes.HLOCAL
        self._ctypes, self._blob, self._crypt32, self._kernel32 = ctypes, DataBlob, crypt32, kernel32

    def _call(self, function, data: bytes, entropy: bytes, flags: int, *, wipe: bool) -> bytes:
        ctypes = self._ctypes
        data_buffer = ctypes.create_string_buffer(data, len(data))
        entropy_buffer = ctypes.create_string_buffer(entropy, len(entropy))
        data_in = self._blob(len(data), ctypes.cast(data_buffer, ctypes.POINTER(ctypes.c_char)))
        entropy_in = self._blob(len(entropy), ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_char)))
        out = self._blob()
        if not function(ctypes.byref(data_in), None, ctypes.byref(entropy_in), None, None, flags, ctypes.byref(out)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            if wipe:  # the opened token: do not leave it in freed memory
                ctypes.memset(out.pbData, 0, out.cbData)
            self._kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))

    def protect(self, data: bytes, entropy: bytes, flags: int) -> bytes:
        return self._call(self._crypt32.CryptProtectData, data, entropy, flags, wipe=False)

    def unprotect(self, blob: bytes, entropy: bytes, flags: int) -> bytes:
        return self._call(self._crypt32.CryptUnprotectData, blob, entropy, flags, wipe=True)


@lru_cache(maxsize=1)
def _system_dpapi() -> _WindowsDpapi | None:
    return _WindowsDpapi() if os.name == "nt" else None


def _dpapi() -> _WindowsDpapi | None:
    """DPAPI of this system, or ``None`` where there is none (every system but Windows). Tests replace it."""
    return _system_dpapi()


def _seal(dpapi: _WindowsDpapi, value: str) -> str:
    blob = dpapi.protect(value.encode("ascii"), ENTROPY, DPAPI_FLAGS)
    return SEALED_PREFIX + base64.b64encode(blob).decode("ascii")


def _is_foreign_blob(exc: OSError) -> bool:
    code = getattr(exc, "winerror", None)
    if code is None:  # not raised by Windows itself (the tests' stand-in): fall back to the plain error number
        code = exc.errno
    return code is not None and (code & 0xFFFFFFFF) in FOREIGN_BLOB_CODES


def _unseal(encoded: str) -> str | None:
    """The token inside a sealed line, or ``None`` when this user cannot open it (another account, a damaged blob, not
    base64). Raises ``_TransientUnseal`` for any other DPAPI failure: that one must not be remembered."""
    dpapi = _dpapi()
    if dpapi is None:
        return None
    try:
        value = dpapi.unprotect(base64.b64decode(encoded, validate=True), ENTROPY, DPAPI_FLAGS).decode("ascii")
    except ValueError:  # not base64 at all, or not ASCII
        return None
    except OSError as exc:
        if _is_foreign_blob(exc):
            return None
        raise _TransientUnseal() from exc
    return value if _valid(value) else None


# ---------------------------------------------------------------- reading
_cache_lock = threading.Lock()
_cache: dict[str, tuple[tuple, bool, str | None]] = {}


def _read(path: Path) -> tuple[bool, str | None]:
    sealed, value, _transient = _read_state(path)
    return sealed, value


def _read_state(path: Path) -> tuple[bool, str | None, bool]:
    """``(sealed, token, transient)`` for ``path``: ``sealed`` says the line has the DPAPI prefix; ``token`` is ``None``
    when the file is missing, malformed, or sealed in a way this user cannot open. ``transient`` says DPAPI failed for
    a passing reason: ``token`` is ``None`` for this call only and the answer is not kept, so the next call asks again.

    The result is kept in memory under the file's ``st_mtime_ns``, ``st_size`` and ``st_ino`` and its line, read from
    the same open handle: NTFS times move in steps of about 15.6 ms, so an in-place rewrite of the same size could
    keep the first three. The lock is held while unsealing, so requests that arrive together (the token check runs
    in a thread pool) ask DPAPI once per change of the file.
    """
    try:
        with open(path, "rb") as handle:
            info = os.fstat(handle.fileno())
            raw = handle.read(MAX_FILE_BYTES + 1)
    except OSError:
        return False, None, False
    key = str(path)
    signature = (info.st_mtime_ns, info.st_size, info.st_ino, raw)
    with _cache_lock:
        cached = _cache.get(key)
        if cached is not None and cached[0] == signature:
            return cached[1], cached[2], False
        sealed, value = False, None
        if len(raw) <= MAX_FILE_BYTES:
            try:
                text = raw.decode("ascii").strip()
            except UnicodeDecodeError:
                text = ""
            sealed = text.startswith(SEALED_PREFIX)
            if sealed:
                try:
                    value = _unseal(text[len(SEALED_PREFIX):])
                except _TransientUnseal:
                    return True, None, True
            elif _valid(text):
                value = text
        if len(_cache) >= CACHE_LIMIT and key not in _cache:
            _cache.clear()
        _cache[key] = (signature, sealed, value)
    return sealed, value, False


def read_token(path: Path) -> str | None:
    """Return the token stored in ``path`` or ``None`` if missing, malformed, or sealed for someone else.

    Takes the sealed line (``maf-dpapi-v1:``, Windows) and the clear text of older files. Never writes.
    """
    return _read(Path(path))[1]


# ---------------------------------------------------------------- writing
def _replace(source: str | Path, target: str | Path) -> None:
    """``os.replace`` with a few retries: on Windows it fails while another process has either file open."""
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(REPLACE_PAUSE_SECONDS)


def _remove(name: str) -> None:
    """Remove a temporary file, retried as ``_replace`` is: on Windows another program (an antivirus) may hold it."""
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.unlink(name)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                return
            time.sleep(REPLACE_PAUSE_SECONDS)
        except OSError:  # already moved into place, or gone
            return


def _temporary(path: Path, line: str) -> str:
    """A temporary file next to ``path`` holding ``line``, mode 0600 and flushed to disk."""
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(name, 0o600)  # mkstemp already uses 0600; on Windows this only touches the read-only bit
    except BaseException:
        _remove(name)
        raise
    return name


def _write(path: Path, line: str) -> None:
    """Put ``line`` in ``path`` atomically; on failure the temporary file is removed and ``path`` is as it was."""
    name = _temporary(path, line)
    try:
        _replace(name, path)
    finally:
        _remove(name)


def _stored_form(value: str) -> str:
    """The line to write for ``value``: sealed where DPAPI exists, else clear text."""
    dpapi = _dpapi()
    if dpapi is None:
        return value
    try:
        return _seal(dpapi, value)
    except OSError as exc:  # DPAPI refused (a broken profile): keep the token usable, as before SEC-T06
        print(f"The GUI token could not be encrypted with Windows DPAPI ({exc}); it is stored in clear text and will "
              "be encrypted at the next start.", file=sys.stderr)
        return value


def _seal_clear_file(path: Path, value: str) -> None:
    """Seal a valid clear-text token with the same value; elsewhere close its mode to 0600.

    If the file cannot be replaced now, it stays in clear text and keeps working, and one line says so."""
    dpapi = _dpapi()
    if dpapi is None:
        try:
            if stat.S_IMODE(path.stat().st_mode) & ~0o600:
                os.chmod(path, 0o600)
        except OSError:
            pass
        return
    try:
        line = _seal(dpapi, value)
    except OSError as exc:  # DPAPI refused (a broken profile): the clear-text file keeps working, as before SEC-T06
        print(f"The GUI token in {path} is still in clear text: Windows DPAPI could not encrypt it ({exc}). "
              "It will be encrypted at the next start.", file=sys.stderr)
        return
    try:
        _write(path, line)
    except OSError:
        print(f"The GUI token in {path} is still in clear text: it could not be replaced now (another program may "
              "have it open). It will be encrypted at the next start.", file=sys.stderr)


def _keep_unreadable(path: Path, line: str) -> Path:
    """Move a sealed file that does not open to ``<name>.unreadable`` (replacing an older one) and put ``line`` in
    its place. If either step fails the old file is put back and the start stops with ``TokenFileError``."""
    kept = path.with_name(path.name + UNREADABLE_SUFFIX)
    message = (f"The GUI token in {path} could not be decrypted and cannot be replaced while another program has it "
               "open. Close the other GUI windows and start again.")
    try:
        name = _temporary(path, line)
    except OSError as exc:
        raise TokenFileError(message) from exc
    try:
        try:
            _replace(path, kept)
        except OSError as exc:
            raise TokenFileError(message) from exc
        try:
            _replace(name, path)
        except OSError as exc:
            try:
                _replace(kept, path)
            except OSError:
                pass
            raise TokenFileError(message) from exc
    finally:
        _remove(name)
    return kept


def ensure_token(path: Path) -> str:
    """Return the stored token, migrating or creating the file as needed (only the launcher calls it).

    * Sealed and readable: used as it is.
    * Clear text and valid: on Windows sealed again with the same value, so open GUI tabs keep working; elsewhere it
      stays in clear text and a mode wider than 0600 is closed to 0600. A file another program holds open stays in
      clear text for now and still works.
    * Sealed but not readable here (another Windows user, damaged, or sealed on Windows and read elsewhere): kept as
      ``<name>.unreadable`` and replaced by a new token; one line on stderr says open tabs need the new link.
    * Sealed, and Windows fails for a passing reason (any error that is not one of ``FOREIGN_BLOB_CODES``): asked
      again ``TRANSIENT_ATTEMPTS`` times; if it still fails the start stops and the file and the token are untouched.
    * Missing, or clear text that is not a token: a new token.

    Raises ``TokenFileError`` when a new token cannot be put in the file or the sealed one cannot be opened right now.
    """
    path = Path(path)
    for attempt in range(TRANSIENT_ATTEMPTS):
        sealed, existing, transient = _read_state(path)
        if not transient:
            break
        if attempt < TRANSIENT_ATTEMPTS - 1:
            time.sleep(TRANSIENT_PAUSE_SECONDS)
    else:
        raise TokenFileError("Windows could not decrypt the GUI token right now. Start the GUI again in a moment.")
    if existing:
        if not sealed:
            _seal_clear_file(path, existing)
        return existing
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise TokenFileError(f"The folder for the GUI token, {path.parent}, could not be created "
                             f"({exc.strerror or exc}). Check that the path is a folder you can write to.") from exc
    token = secrets.token_urlsafe(32)
    line = _stored_form(token)
    if sealed:
        kept = _keep_unreadable(path, line)
        print(f"The GUI token in {path} could not be decrypted (made by another Windows user, or damaged). "
              f"A new token was created and the old file was kept as {kept}. "
              "Open GUI tabs must be opened again from the new link.", file=sys.stderr)
        return token
    try:
        _write(path, line)
    except OSError as exc:
        raise TokenFileError(f"A new GUI token could not be written to {path} ({exc.strerror or exc}). "
                             "Close the other GUI windows and start again.") from exc
    return token
