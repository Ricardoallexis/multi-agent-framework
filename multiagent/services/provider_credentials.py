# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""Save one provider key to the environment file read by Settings at startup."""
from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import threading
import unicodedata
from pathlib import Path

from ..config import LOCAL_ROOT
from .errors import INVALID_REQUEST, OPERATION_FAILED, ServiceError


KEY_NAMES = {"gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY"}
MAX_KEY_LENGTH = 4096
_write_lock = threading.Lock()


def _assignment(line: str, name: str) -> bool:
    return re.match(r"^\s*(?:export\s+)?" + re.escape(name) + r"\s*=", line) is not None


def _replace_line(lines: list[str], name: str, value: str, newline: str) -> list[str]:
    positions = [index for index, line in enumerate(lines) if _assignment(line, name)]
    if len(positions) > 1:
        raise ServiceError(INVALID_REQUEST, "Duplicate active setting in the environment file", status=422)
    replacement = name + "=" + value
    if positions:
        old = lines[positions[0]]
        ending = "\r\n" if old.endswith("\r\n") else "\n" if old.endswith("\n") else ""
        lines[positions[0]] = replacement + ending
    else:
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += newline
        lines.append(replacement + newline)
    return lines


def save_key(provider: str, key: str, *, enable_openai: bool | None = None) -> dict[str, object]:
    """Save a key without returning, logging or embedding its value in errors."""
    if provider not in KEY_NAMES:
        raise ServiceError(INVALID_REQUEST, "Unknown provider", status=404)
    if (not isinstance(key, str) or not key.strip() or len(key) > MAX_KEY_LENGTH or "${" in key   # dotenv would expand it
            or any(unicodedata.category(char) in {"Cc", "Zl", "Zp"} for char in key)):
        raise ServiceError(INVALID_REQUEST, "Invalid provider key", status=422)
    if provider != "openai" and enable_openai is not None:
        raise ServiceError(INVALID_REQUEST, "OpenAI activation is only available for OpenAI", status=422)
    if enable_openai is not None and type(enable_openai) is not bool:
        raise ServiceError(INVALID_REQUEST, "Invalid OpenAI activation choice", status=422)

    path = LOCAL_ROOT / ".env"
    with _write_lock:
        temporary: str | None = None
        try:
            if path.is_symlink():
                raise ServiceError(OPERATION_FAILED, "Environment file must be a regular writable file", status=409)
            if path.exists():
                mode = path.stat().st_mode
                if not stat.S_ISREG(mode) or not mode & stat.S_IWUSR or not os.access(path, os.W_OK):
                    raise ServiceError(OPERATION_FAILED, "Environment file must be a regular writable file", status=409)
                original = path.read_bytes()
            else:
                original = b""
            content = original.decode("utf-8")
            newline = "\r\n" if b"\r\n" in original else "\n"
            lines = content.splitlines(keepends=True)
            _replace_line(lines, KEY_NAMES[provider], json.dumps(key, ensure_ascii=False), newline)
            if provider == "openai" and enable_openai is True:
                _replace_line(lines, "OPENAI_ENABLED", "true", newline)
            updated = "".join(lines).encode("utf-8")
            with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".env-", delete=False) as handle:
                temporary = handle.name
                os.chmod(temporary, stat.S_IRUSR | stat.S_IWUSR)
                handle.write(updated)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            temporary = None
        except ServiceError:
            raise
        except (OSError, UnicodeError):
            raise ServiceError(OPERATION_FAILED, "Could not save the environment file", status=409) from None
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
    return {"saved": True, "restart_required": True, "provider": provider}
