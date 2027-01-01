# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Envelope services: task envelopes, task results, artifact references and event cursors.

Contract fixed by ORQ-T22; implemented by ORQ-T25 on the envelope store
(``multiagent.db.envelope_store``, ORQ-T23), the pure envelope validation
(``multiagent.tasks.envelopes``, ORQ-T24) and the single task transition
function of ``services.tasks`` (ORQ-T25). Available as
``ApplicationServices.envelopes``.

A **task envelope** (``multiagent.task_envelope/1``) is what an agent needs to
start a task and nothing more: objective, effective status, dependencies *by
reference*, file scope, effective gate, base commit and the event sequence to
read from. It is computed, never stored, and carries only data and references:
no commands, credentials or absolute paths of the user.

A **task result** (``multiagent.task_result/1``) is what an agent delivers: a
bounded summary, decisions, contract changes, tests not run, requests and the
patch as a blob by sha256. Dependents receive the result, not the conversation.
Submitting it also performs the ``submit`` transition in one transaction and is
idempotent for the same task, attempt and patch with the same content.

References are text: ``result://<task_id>/<attempt>``, ``blob:sha256:<hex>``,
``doc://<relative path>[#anchor][@commit]``, ``report://<id>`` and
``rules@sha256:<hex>``. The core resolves ``result:``, ``blob:`` and task-scoped
``report:``; the others are validated and returned as text. A blob is content
addressed, stored once, and read by ranges so that
what is not requested never enters the agent's context.

Each consumer keeps a cursor over the team event log. Reading events does not
move the cursor; ``ack_events`` does (at-least-once delivery, recoverable after
an interruption).

A task's context can also be **summarized** (CMP-T05, ``multiagent.context.snapshot``): when an attempt ends
(``submit_result``) or on request (``refresh_task_context``), and only while the ``tasks`` context profile is enabled,
the context is measured and, at the threshold, the old part of it becomes a validated summary stored as a blob and
linked from ``context_refs``. ``read_task_context`` returns the envelope, the snapshot and the events after its cursor.

Every method returns JSON-ready data and raises only ``ServiceError``:
``not_found`` (unknown task, result, blob or reference), ``invalid_request``
(malformed data or reference, a value over its limit, an unresolvable scheme)
or ``invalid_state`` (the task status does not allow the operation, the actor
is not the assignee, or a result with the same key already has other content).
"""
from __future__ import annotations

import base64
import errno
import hashlib
import hmac
import json
import logging
import mimetypes
import ntpath
import os
import re
import sqlite3
import stat
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..context.estimate import (
    EVENT_CONTEXT_WARNING,
    LEVEL_OK,
    LEVEL_THRESHOLD,
    ContextSettings,
    context_settings_for_tasks,
    estimate_context,
)
from ..context.snapshot import (
    CONTEXT_ACTOR,
    EVENT_CONTEXT_SNAPSHOT_LINKED,
    REASON_INTERNAL_ERROR,
    SNAPSHOT_MEDIA_TYPE,
    ScopeTask,
    Snapshot,
    SnapshotError,
    build_package,
    check_pinned_in_packages,
    compacted_payload,
    event_ids,
    measure_context,
    parse_snapshot,
    pending_instruction,
    plan_snapshot,
    skipped_payload,
    snapshot_bytes,
    snapshot_document,
    split_scope,
    warning_payload,
    warning_reported,
)
from ..context.summary import SummaryAccess, SummaryPolicy, ValidationIssue, summarize_context
from ..context.workflow import EVENT_CONTEXT_COMPACTED, EVENT_CONTEXT_COMPACTION_SKIPPED, minimum_summary_tokens
from ..db.envelope_store import HARD_MAX_BLOB_BYTES, EnvelopeStore
from ..egress_guard import redact as _redact
from ..secret_gate import scan_text as _scan_secrets
from ..tasks import graph
from ..tasks import release as release_policy
from ..tasks.envelopes import (
    MAX_CONSTRAINT_CHARS,
    MAX_CONSTRAINTS,
    MAX_CONTEXT_REFS,
    MAX_PATH_CHARS,
    MAX_REFERENCE_CHARS,
    MAX_RESULT_BYTES,
    MAX_REVIEW_FEEDBACK_CHARS,
    MAX_REVIEW_RESULT_REFS,
    PREVIOUS_CHAT_NOTE,
    REFERENCE_SCHEMES,
    RESOLVABLE_SCHEMES,
    TASK_ENVELOPE_SCHEMA,
    TASK_RESULT_SCHEMA,
    EnvelopeError,
    blob_ref,
    build_task_envelope,
    canonical_json,
    task_envelope_sha256,
    parse_reference,
    patch_sha256,
    result_ref,
    split_overlong_texts,
    unchanged_envelope,
    validate_reference,
    validate_task_result,
)
from .errors import INVALID_REQUEST, INVALID_STATE, NOT_FOUND, ServiceError, service_errors
from .hold import continuity_of
from .tasks import _TASK_ID, TERMINAL_STATES, _text

if TYPE_CHECKING:
    from . import ApplicationServices

__all__ = [
    "DEFAULT_BLOB_MAX_BYTES",
    "DEFAULT_READ_BYTES",
    "EVENT_TYPES",
    "EnvelopeServices",
    "MAX_READ_BYTES",
    "MAX_REPORT_FILE_BYTES",
    "MAX_REFERENCE_CHARS",
    "MAX_RESULT_BYTES",
    "REFERENCE_SCHEMES",
    "RESOLVABLE_SCHEMES",
    "TASK_ENVELOPE_SCHEMA",
    "TASK_RESULT_SCHEMA",
]

_logger = logging.getLogger(__name__)

DEFAULT_BLOB_MAX_BYTES = 8 * 1024 * 1024
DEFAULT_READ_BYTES = 64 * 1024
MAX_READ_BYTES = 1024 * 1024
MAX_REPORT_FILE_BYTES = 1024 * 1024
MAX_CONSUMER_CHARS = 100
MAX_EVENT_TYPE_CHARS = 64
MAX_READ_EVENTS = 1000
MAX_MODEL_ID_CHARS = 100
EVENT_TYPES = ("result.submitted", "task.context_updated", "result.recovered")

_COMMIT = re.compile(r"[0-9a-f]{7,40}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_MEDIA_TYPE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*")
_GROUP_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
_TEXT_MEDIA_TYPES = ("application/json", SNAPSHOT_MEDIA_TYPE)
# The context cannot change while the gate validates the delivery, nor once the task is closed.
_FROZEN_STATES = (*TERMINAL_STATES, "validating")
_EVENT_BATCH = 500
# Tasks carry no data class or grants, so the summary of their context is made with none: only local models that
# need no permission may see it (never more permissive than the work).
_TASK_SUMMARY_ACCESS = SummaryAccess(
    data_class="non_sensitive", authorized_data_classes=frozenset({"non_sensitive"}),
    effective_permissions=frozenset())


def _invalid(field: str, message: str, **details: Any) -> ServiceError:
    return ServiceError(INVALID_REQUEST, message, status=422, details={"field": field, **details})


def _conflict(message: str, **details: Any) -> ServiceError:
    return ServiceError(INVALID_STATE, message, status=409, details=details)


def _missing(kind: str, identifier: str) -> ServiceError:
    return ServiceError(NOT_FOUND, f"{kind} not found: {identifier}", status=404, details={kind.lower(): identifier})


def _from_envelope_error(error: EnvelopeError) -> ServiceError:
    # ORQ-T69: why and where in ``details`` (``reason``, ``index``, ``limit``) when the validation says so.
    extra = {name: getattr(error, name, None) for name in ("reason", "index", "limit")}
    return _invalid(error.field, str(error), **{name: value for name, value in extra.items() if value is not None})


# -------- results that were refused or are recovered (ORQ-T69) --------
# Both live in the framework's own store (``settings.data_dir``), never in the work folder of a task.
REJECTED_RESULTS_DIR = "rejected-results"
RECOVERED_RESULTS_DIR = "recovered-results"
RECOVERED_EVENT = "result.recovered"
RECOVER_APPROVAL_KIND = "result_recover"
RECOVER_MESSAGE = 'Complete this request in "Approvals"'
MAX_RECOVERY_SOURCE_CHARS = 100
MAX_RECOVERY_SUMMARY_CHARS = 160
MAX_APPROVAL_LOCATION_CHARS = 300          # what ``user_approvals.request`` accepts for a description
NOT_APPROVERS = ("system:", "executor:", "agent:")
_REJECTED_SOURCE = re.compile(r"rejected:([1-9][0-9]{0,8})")
_WINDOWS_DEVICE = re.compile(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?")


def result_file(data_dir: Path, folder: str, task_id: str, attempt: int) -> Path:
    """``<data_dir>/<folder>/<task_id>/<attempt>.json``; ``ValueError`` for a task id that cannot name a folder, or
    when a link (symlink or junction) under ``data_dir`` would take the file out of it."""
    if (not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id) or task_id.endswith(".")
            or _WINDOWS_DEVICE.fullmatch(task_id)):
        raise ValueError(f"{task_id!r} cannot name a folder")
    path = Path(data_dir) / folder / task_id / f"{int(attempt)}.json"
    _within(Path(data_dir), path)
    return path


def _within(root: Path, path: Path) -> None:
    """``ValueError`` when ``path``, with its links followed, is not inside ``root``."""
    try:
        inside = path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):            # a link loop, or a part that cannot be read
        inside = False
    if not inside:
        raise ValueError("A link takes this file out of the framework's data folder")


def _previous_chat_excerpt(text: str) -> str:
    """The start and the end of an approved context, 2,500 characters at most, for an attempt after the first.

    The secrets of the whole text are masked before it is cut: a key cut in two no longer looks like one, and the secret
    gate, which only sees the excerpt, would let the piece go. Masked again because a mask can bring two parts together.
    """
    for _ in range(3):
        found = _scan_secrets(text)
        if not found:
            break
        text = _redact(text, found)
    return text if len(text) <= 2500 else text[:1249] + "…" + text[-1250:]


def secret_types_in(text: str, ours: Iterable[str]) -> list[str]:
    """The kinds of secret ``secret_gate.scan_text`` finds in ``text``, once the ids the framework made are taken out.

    A task id such as ``gui-executor-<hex>`` is long and looks random: it is not what anyone wrote, so it is taken out
    first, as the gate of what is sent does (``ExecutorServices._secret_gate``). Only the kinds are returned.
    """
    for value in sorted((item for item in set(ours) if isinstance(item, str) and len(item) >= 8), key=len,
                        reverse=True):
        text = text.replace(value, "·")
    return sorted({kind for _, _, kind in _scan_secrets(text)})


def _write_file(path: Path, content: bytes, *, root: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _within(Path(root), path)                  # again once the folders exist: a link made meanwhile is refused too
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(content)
    os.replace(temporary, path)


def keep_rejected_result(data_dir: Path, task_id: str, attempt: int, envelope: Any, *, agent: str) -> dict[str, Any]:
    """Keep an envelope that ``submit_result`` refused; return the small facts its event may carry.

    The canonical JSON of the envelope as the run printed it goes to
    ``<data_dir>/rejected-results/<task_id>/<attempt>.json`` (``stored`` true and ``ref`` ``rejected://<task>/<n>``).
    It is not kept when it is over :data:`MAX_RESULT_BYTES` (``withheld: "too_large"``) or when
    ``secret_gate.scan_text`` finds something in it (``withheld: "secret_found"`` and only the kinds; no part of the
    text and no digest). The facts never hold the text itself.
    """
    try:
        content = canonical_json(envelope)
    except (TypeError, ValueError):
        return {"stored": False, "withheld": "not_json"}
    facts: dict[str, Any] = {"bytes": len(content)}
    if len(content) > MAX_RESULT_BYTES:
        return {**facts, "sha256": hashlib.sha256(content).hexdigest(), "stored": False, "withheld": "too_large"}
    found = secret_types_in(content.decode("utf-8"), (task_id, agent))
    if found:
        return {**facts, "stored": False, "withheld": "secret_found", "secret_types": found}
    facts["sha256"] = hashlib.sha256(content).hexdigest()
    try:
        _write_file(result_file(data_dir, REJECTED_RESULTS_DIR, task_id, attempt), content, root=data_dir)
    except (OSError, ValueError):
        return {**facts, "stored": False, "withheld": "write_failed"}
    return {**facts, "stored": True, "ref": f"rejected://{task_id}/{int(attempt)}"}


def _recovery_location(source: str, executor: str, summary: str) -> dict[str, str]:
    """What the card in «Aprobaciones» shows: where the result came from, who produced it and its summary, cut."""
    flat = " ".join(str(summary).split())
    room = MAX_RECOVERY_SUMMARY_CHARS
    while True:
        text = flat if len(flat) <= room else flat[:max(room - 1, 0)].rstrip() + "…"
        location = {"source": source, "executor": executor, "summary": text}
        if len(str(location)) <= MAX_APPROVAL_LOCATION_CHARS or room <= 0:
            return location
        room -= 10


def _event_payload(text: Any) -> dict[str, Any]:
    """The payload of a stored team event, or ``{}`` when it is not a JSON object."""
    try:
        payload = json.loads(text or "{}")
    except (TypeError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _integer(field: str, value: Any, *, minimum: int, maximum: int | None = None) -> int:
    if (isinstance(value, bool) or not isinstance(value, int) or value < minimum
            or (maximum is not None and value > maximum)):
        bounds = f">= {minimum}" if maximum is None else f"between {minimum} and {maximum}"
        raise _invalid(field, f"{field} must be an integer {bounds}", value=repr(value))
    return value


def _consumer(value: Any) -> str:
    return _text("consumer", value, maximum=MAX_CONSUMER_CHARS)


def _scope(value: Any) -> str:
    """``""`` (the whole team), ``group:<id>`` or ``task:<id>``."""
    if value == "":
        return ""
    if isinstance(value, str):
        kind, _, identifier = value.partition(":")
        if (kind == "group" and _GROUP_ID.fullmatch(identifier)) or (kind == "task" and _TASK_ID.fullmatch(identifier)):
            return value
    raise _invalid("scope", f"scope must be '', group:<id> or task:<id>: {value!r}")


def _is_text(media_type: str) -> bool:
    return media_type.startswith("text/") or media_type in _TEXT_MEDIA_TYPES


def _utf8_text(data: bytes, *, at_end: bool) -> str | None:
    """``data`` as UTF-8, or ``None`` when it is not UTF-8.

    Inside the blob (``at_end`` false) a character cut by the end of the range
    is left out; at the end of the blob an incomplete character is not UTF-8.
    """
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        if at_end or exc.reason != "unexpected end of data" or len(data) - exc.start > 3:
            return None
        try:
            return data[:exc.start].decode("utf-8")
        except UnicodeDecodeError:
            return None


def _report_parts(ref: str) -> tuple[str, ...]:
    if (not isinstance(ref, str) or not ref or len(ref) > MAX_PATH_CHARS
            or any(ord(char) < 32 or ord(char) == 127 for char in ref) or "\\" in ref
            or ref.startswith("/") or ntpath.splitdrive(ref)[0] or ":" in ref):
        raise _invalid("ref", "Report path must be relative to the task work folder")
    parts = tuple(ref.split("/"))
    if any(part in ("", ".", "..") or (os.name == "nt" and part.endswith((".", " "))) for part in parts):
        raise _invalid("ref", "Report path contains an invalid component")
    return parts


def _open_posix_report(root: Path, parent: Path, identity: tuple[int, int], parts: tuple[str, ...]):
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise _invalid("ref", "Safe report reads are unavailable on this platform")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    directory = os.open(parent, flags | os.O_DIRECTORY)
    try:
        opened = os.fstat(directory)
        current = os.stat(parent, follow_symlinks=False)
        if ((opened.st_dev, opened.st_ino) != identity
                or (current.st_dev, current.st_ino) != identity):
            raise _invalid("ref", "Report parent changed during opening")
        for part in (root.name, *parts[:-1]):
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=directory)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise _invalid("ref", "Report must be a regular file")
            return os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise
    finally:
        os.close(directory)


if os.name == "nt":
    def _windows_handle_identity(handle) -> tuple[int, int]:
        """Return the full volume and file identity used by Windows os.stat."""
        import ctypes
        from ctypes import wintypes

        class FileIdInfo(ctypes.Structure):
            _fields_ = [("VolumeSerialNumber", ctypes.c_ulonglong),
                        ("FileId", ctypes.c_ubyte * 16)]

        class FileInformation(ctypes.Structure):
            _fields_ = [("dwFileAttributes", wintypes.DWORD), ("ftCreationTime", wintypes.FILETIME),
                        ("ftLastAccessTime", wintypes.FILETIME), ("ftLastWriteTime", wintypes.FILETIME),
                        ("dwVolumeSerialNumber", wintypes.DWORD), ("nFileSizeHigh", wintypes.DWORD),
                        ("nFileSizeLow", wintypes.DWORD), ("nNumberOfLinks", wintypes.DWORD),
                        ("nFileIndexHigh", wintypes.DWORD), ("nFileIndexLow", wintypes.DWORD)]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                        ctypes.c_void_p, wintypes.DWORD]
        kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
        kernel.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileInformation)]
        kernel.GetFileInformationByHandle.restype = wintypes.BOOL

        def legacy_identity() -> tuple[int, int]:
            info = FileInformation()
            if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
                raise OSError(ctypes.get_last_error(), "Cannot inspect report handle")
            return info.dwVolumeSerialNumber, (info.nFileIndexHigh << 32) | info.nFileIndexLow

        info = FileIdInfo()
        if not kernel.GetFileInformationByHandleEx(handle, 18, ctypes.byref(info), ctypes.sizeof(info)):
            error = ctypes.get_last_error()
            if error in (1, 50, 87):  # The filesystem does not support FileIdInfo.
                return legacy_identity()
            raise OSError(error, "Cannot inspect report handle")
        file_id = int.from_bytes(info.FileId, "little")
        if not file_id:
            return info.VolumeSerialNumber, legacy_identity()[1]
        return info.VolumeSerialNumber, file_id


def _open_windows_report(root: Path, parent: Path, identity: tuple[int, int], parts: tuple[str, ...]):
    # Relative native opens keep each parent directory handle fixed across a rename or link swap.
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class UnicodeString(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT),
                    ("Buffer", ctypes.c_void_p)]

    class ObjectAttributes(ctypes.Structure):
        _fields_ = [("Length", wintypes.ULONG), ("RootDirectory", wintypes.HANDLE),
                    ("ObjectName", ctypes.POINTER(UnicodeString)), ("Attributes", wintypes.ULONG),
                    ("SecurityDescriptor", ctypes.c_void_p), ("SecurityQualityOfService", ctypes.c_void_p)]

    class IoStatusBlock(ctypes.Structure):
        _fields_ = [("Status", ctypes.c_void_p), ("Information", ctypes.c_void_p)]

    class FileInformation(ctypes.Structure):
        _fields_ = [("dwFileAttributes", wintypes.DWORD), ("ftCreationTime", wintypes.FILETIME),
                    ("ftLastAccessTime", wintypes.FILETIME), ("ftLastWriteTime", wintypes.FILETIME),
                    ("dwVolumeSerialNumber", wintypes.DWORD), ("nFileSizeHigh", wintypes.DWORD),
                    ("nFileSizeLow", wintypes.DWORD), ("nNumberOfLinks", wintypes.DWORD),
                    ("nFileIndexHigh", wintypes.DWORD), ("nFileIndexLow", wintypes.DWORD)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    native = ctypes.WinDLL("ntdll")
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileInformation)]
    kernel.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    native.NtCreateFile.argtypes = [ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD,
                                    ctypes.POINTER(ObjectAttributes), ctypes.POINTER(IoStatusBlock),
                                    ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG, wintypes.ULONG,
                                    wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG]
    native.NtCreateFile.restype = ctypes.c_long

    def check(handle, directory: bool) -> FileInformation:
        info = FileInformation()
        if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise OSError(ctypes.get_last_error(), "Cannot inspect report handle")
        attrs = info.dwFileAttributes
        if attrs & 0x400 or bool(attrs & 0x10) != directory:  # reparse point / directory
            raise _invalid("ref", "Report path contains a link or an invalid file type")
        return info

    def open_parent():
        handle = kernel.CreateFileW(str(parent), 0x80 | 0x20, 7, None, 3,
                                    0x02000000 | 0x00200000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise OSError(ctypes.get_last_error(), "Cannot open report parent")
        handles.append(handle)
        return handle

    handles = []
    try:
        reference = open_parent()
        check(reference, True)
        if _windows_handle_identity(reference) != identity:
            raise _invalid("ref", "Report parent changed during opening")
        current = open_parent()
        check(current, True)
        if _windows_handle_identity(current) != identity:
            raise _invalid("ref", "Report parent changed during opening")
        current_stat = os.stat(parent, follow_symlinks=False)
        if (current_stat.st_dev, current_stat.st_ino) != identity:
            raise _invalid("ref", "Report parent changed during opening")
        components = (root.name, *parts)
        for index, part in enumerate(components):
            directory = index != len(components) - 1
            name = ctypes.create_unicode_buffer(part)
            name_bytes = len(part.encode("utf-16-le"))  # a character beyond U+FFFF takes four bytes
            unicode_name = UnicodeString(name_bytes, name_bytes + 2,
                                         ctypes.cast(name, ctypes.c_void_p).value)
            attributes = ObjectAttributes(ctypes.sizeof(ObjectAttributes), current,
                                          ctypes.pointer(unicode_name), 0x40, None, None)
            status = IoStatusBlock()
            child = wintypes.HANDLE()
            access = 0x80 | 0x100000 | (0x20 if directory else 0x1)
            options = 0x00200000 | 0x20 | (0x1 if directory else 0x40)
            result = native.NtCreateFile(ctypes.byref(child), access, ctypes.byref(attributes),
                                         ctypes.byref(status), None, 0, 7, 1, options, None, 0)
            if result < 0:
                if result & 0xffffffff in (0xC00000BA, 0xC0000103):
                    raise _invalid("ref", "Report path contains an invalid file type")
                raise OSError("Cannot open report component")
            current = child.value
            handles.append(current)
            check(current, directory)
        fd = msvcrt.open_osfhandle(current, os.O_RDONLY | os.O_BINARY)
        handles.pop()  # The file object owns this handle now.
        try:
            return os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise
    finally:
        for handle in reversed(handles):
            kernel.CloseHandle(handle)


class EnvelopeServices:
    def __init__(self, services: ApplicationServices):
        self._services = services
        self._store: EnvelopeStore | None = None
        # Size limit of one blob (contract §4); configurable up to the store's hard limit.
        self.blob_max_bytes = DEFAULT_BLOB_MAX_BYTES

    @property
    def store(self) -> EnvelopeStore:
        # Created on first use, like the task store.
        if self._store is None:
            self._store = EnvelopeStore(self._services.system.db)
        return self._store

    @property
    def _tasks(self):
        return self._services.tasks

    # -------- helpers --------
    def _task_or_missing(self, task_id: str, conn: sqlite3.Connection) -> dict[str, Any]:
        task = self._tasks.store.get_task(task_id, conn=conn) if isinstance(task_id, str) else None
        if task is None:
            raise _missing("Task", str(task_id))
        return task

    @staticmethod
    def _result_view(row: Mapping[str, Any]) -> dict[str, Any]:
        return {**row["result"], "ref": result_ref(row["task_id"], row["attempt"]),
                "result_sha256": row["result_sha256"], "created_at": row["created_at"]}

    def _cursor_view(self, consumer: str, scope: str, conn: sqlite3.Connection) -> dict[str, Any]:
        return {"consumer": consumer, "scope": scope, "seq": self.store.get_cursor(consumer, scope, conn=conn),
                "head": self.store.event_head(conn=conn)}

    # -------- task context and envelope --------
    @service_errors
    def set_task_context(self, task_id: str, *, actor: str, base_commit: str | None = None,
                         context_refs: Iterable[str] | None = None,
                         constraints: Iterable[str] | None = None,
                         expected_revision: int | None = None,
                         _snapshot_scope: str | None = None) -> dict[str, Any]:
        """Set the base commit, context references and constraints of a task; event ``task.context_updated``.

        Only the given fields change; ``revision`` goes up. Context references
        follow the reference grammar; constraints are plain data, never executed.
        ``expected_revision``, when supplied, is checked atomically. Internal
        snapshot links merge references here and emit ``context_snapshot_linked``.
        Returns the task with its ``base_commit``, ``context_refs`` and ``constraints``.
        Errors: ``not_found``, ``invalid_request`` (format or limits, or no field
        given), ``invalid_state`` (the task is terminal or ``validating``).
        """
        actor = _text("actor", actor, maximum=100)
        if expected_revision is not None and (isinstance(expected_revision, bool)
                                              or not isinstance(expected_revision, int) or expected_revision < 1):
            raise _invalid("expected_revision", "expected_revision must be a positive integer")
        fields: list[str] = []
        if base_commit is not None:
            if base_commit != "" and not (isinstance(base_commit, str) and _COMMIT.fullmatch(base_commit)):
                raise _invalid("base_commit", "base_commit must be empty or 7 to 40 lowercase hex characters")
            fields.append("base_commit")
        refs: list[str] | None = None
        if context_refs is not None:
            if isinstance(context_refs, (str, bytes)):
                raise _invalid("context_refs", "context_refs must be a list")
            refs = []
            try:
                for raw in context_refs:
                    ref = validate_reference(raw, field="context_refs")
                    if ref not in refs:
                        refs.append(ref)
            except EnvelopeError as error:
                raise _from_envelope_error(error) from None
            if len(refs) > MAX_CONTEXT_REFS:
                raise _invalid("context_refs", f"context_refs has more than {MAX_CONTEXT_REFS} references")
            fields.append("context_refs")
        texts: list[str] | None = None
        if constraints is not None:
            if isinstance(constraints, (str, bytes)):
                raise _invalid("constraints", "constraints must be a list")
            texts = [_text("constraints", raw, maximum=MAX_CONSTRAINT_CHARS) for raw in constraints]
            if len(texts) > MAX_CONSTRAINTS:
                raise _invalid("constraints", f"constraints has more than {MAX_CONSTRAINTS} items")
            fields.append("constraints")
        if not fields:
            raise _invalid("context", "Give at least one of base_commit, context_refs or constraints")
        with self._tasks.store.transaction() as conn:
            task = self._task_or_missing(task_id, conn)
            if expected_revision is not None and task["revision"] != expected_revision:
                raise _conflict("Task revision changed", task_id=task_id,
                                expected_revision=expected_revision, revision=task["revision"])
            if task["state"] in _FROZEN_STATES:
                raise _conflict(f"Cannot change the context of a task that is {task['state']}", task_id=task_id,
                                status=task["state"])
            if _snapshot_scope is not None:
                # Merge under the same write transaction as the revision check and update.
                current = list((self.store.task_context(task_id, conn=conn) or {}).get("context_refs", []))
                ref = refs[0]
                refs = []
                placed = False
                for item in current:
                    if item == ref or self._is_snapshot_of(item, _snapshot_scope):
                        if not placed:
                            refs.append(ref)
                            placed = True
                    else:
                        refs.append(item)
                if not placed:
                    refs.append(ref)
                if len(refs) > MAX_CONTEXT_REFS:
                    raise _conflict("No room for the snapshot reference", task_id=task_id)
                if refs == current:
                    return {**self._tasks._task_view(task_id, conn), **(self.store.task_context(task_id, conn=conn) or {})}
            self.store.set_task_context(conn, task_id, base_commit=base_commit, context_refs=refs,
                                        constraints=texts)
            self._tasks._bump(conn, task)
            event_type = EVENT_CONTEXT_SNAPSHOT_LINKED if _snapshot_scope is not None else "task.context_updated"
            self._tasks.store.append_event(conn, event_type, actor=actor, group_id=task["group_id"],
                                           task_id=task_id, payload={"fields": fields})
            return {**self._tasks._task_view(task_id, conn), **(self.store.task_context(task_id, conn=conn) or {})}

    @service_errors
    def get_envelope(self, task_id: str, *, known_hash: str | None = None, data_class: str | None = None) -> dict[str, Any]:
        """The task envelope, or ``{"unchanged": true, "hash": ..., "revision": ...}`` when ``known_hash`` matches.

        The hash is the sha256 of the canonical JSON of the envelope without
        ``events_after`` (sorted keys, compact separators, UTF-8), so an event
        of another task does not invalidate it. Dependencies appear with their
        status and, when they have a result, the ``result_ref`` of its latest
        attempt; ``artifact_refs`` lists the patch blobs of those results. A
        task without an objective uses its title. ``events_after`` is the head
        of the team event log when the envelope is computed; read the events
        after it with a cursor (``read_events``), not through the hash.
        ``data_class`` (MOD-T04) is only passed through by a caller that resolved it from a trusted source; the envelope
        carries it when given and is otherwise as before.
        ``review_feedback`` (ORQ-T68) is added only on an attempt whose previous attempt a review sent back: the
        reviewer's comment, the cause of the change request and the reviewers' result references (see
        ``_review_feedback``). A first attempt, or a restart no review asked for, keeps its envelope byte for byte.
        Errors: ``not_found``, ``invalid_request`` (``known_hash``).
        """
        if known_hash is not None and not (isinstance(known_hash, str) and _SHA256.fullmatch(known_hash)):
            raise _invalid("known_hash", "known_hash must be 64 lowercase hex characters")
        if not isinstance(task_id, str):
            raise _invalid("task_id", "task_id must be text")
        with self._tasks.store.db.connect() as conn:
            # The head first: events_after is never ahead of the data, so a reader that
            # starts there sees every later change (at worst one it already reflects).
            head = self.store.event_head(conn=conn)
            tasks, deps = self._tasks._snapshot(conn)
            if task_id not in tasks:
                raise _missing("Task", str(task_id))
            if self._tasks.store.legacy_release_dependencies(task_id=task_id, conn=conn):
                raise _conflict("This task has legacy release dependencies; request context v2",
                                task_id=task_id, required_capability="release_dependencies/v1")
            task = tasks[task_id]
            states = self._tasks._states(tasks)
            depends_on: list[dict[str, Any]] = []
            artifacts: list[str] = []
            for dep in deps:
                if dep["task_id"] != task_id:
                    continue
                other = dep["depends_on_id"]
                item = {"task_id": other, "requires": dep["requires"],
                        "status": graph.effective_status(other, states, deps)}
                latest = self.store.latest_result(other, conn=conn)
                if latest is not None:
                    item["result_ref"] = result_ref(other, latest["attempt"])
                    if latest["patch_sha256"]:
                        artifacts.append(blob_ref(latest["patch_sha256"]))
                depends_on.append(item)
            context = self.store.task_context(task_id, conn=conn) or {}
            gate = task["gate"] or self._tasks._group_or_missing(task["group_id"], conn).get("default_gate", [])
            feedback = self._review_feedback(conn, task_id, task["attempt"], deps)
            previous = None
            link = continuity_of(task).get("previous_chat")
            if isinstance(link, Mapping):
                sha = link.get("blob_sha256")
                try:
                    if not isinstance(sha, str) or self.store.get_blob(sha, conn=conn) is None:
                        raise FileNotFoundError("context blob row missing")
                    data = self.store.read_blob(sha)
                    if hashlib.sha256(data).hexdigest() != sha:
                        raise ValueError("context blob hash mismatch")
                    text = data.decode("utf-8")
                    if len(text) != link.get("chars"):
                        raise ValueError("context length mismatch")
                except (OSError, ValueError, UnicodeError) as exc:
                    raise ServiceError("context_not_saved", "The previous chat context is unavailable.",
                                       status=500) from exc
                complete = task["attempt"] <= 1 or len(text) <= 2500
                if not complete:
                    text = _previous_chat_excerpt(text)
                previous = {"mode": link["mode"], "complete": complete,
                            "note": PREVIOUS_CHAT_NOTE, "text": text}
        try:
            envelope = build_task_envelope(
                task_id=task_id, group_id=task["group_id"], revision=task["revision"], attempt=task["attempt"],
                assignee=task["assignee"] or None, status=graph.effective_status(task_id, states, deps),
                objective=task["objective"] or task["title"], depends_on=depends_on, artifact_refs=artifacts,
                context_refs=context.get("context_refs", []), file_scope=task["file_scope"],
                constraints=context.get("constraints", []), gate=gate,
                base_commit=context.get("base_commit", ""), events_after=head, data_class=data_class,
                review_feedback=feedback, previous_chat=previous)
        except EnvelopeError as error:
            raise _from_envelope_error(error) from None
        if known_hash is not None and known_hash == task_envelope_sha256(envelope):
            return unchanged_envelope(envelope)
        return envelope

    def _review_feedback(self, conn: sqlite3.Connection, task_id: str, attempt: int,
                         deps: Iterable[Mapping[str, Any]]) -> dict[str, Any] | None:
        """What sent the previous attempt back (ORQ-T68, friction 4), for the envelope of the current one; or ``None``.

        The previous attempt runs from its start to the start of the current one (``task.started``, or a
        ``task.resumed`` that began a new epoch). In that window: the latest ``review.rejected`` comment of that
        attempt, the latest ``task.changes_requested`` cause, the result references attached to a rejection
        (``POST /gui/api/tasks/{id}/review``) and the latest result each reviewer submitted (a reviewer is a task that
        depends on this one). Without a rejection or a change request in it there is nothing to say.
        """
        previous = attempt - 1
        if previous < 1:
            return None
        rows = conn.execute(
            "SELECT seq, type, cause, payload_json FROM team_events WHERE task_id=? AND type IN "
            "('task.started','task.resumed','review.rejected','task.changes_requested') ORDER BY seq",
            (task_id,)).fetchall()
        events = [(row["seq"], row["type"], row["cause"] or "", _event_payload(row["payload_json"])) for row in rows]
        starts = [seq for seq, kind, _, payload in events
                  if kind == "task.started" or (kind == "task.resumed" and payload.get("epoch_start") is True)]
        if not starts:
            return None
        low, high = (starts[-2] if len(starts) > 1 else 0), starts[-1]
        comment = cause = ""
        attached: list[str] = []
        sent_back = False
        for seq, kind, text, payload in events:
            if not low < seq < high:
                continue
            if kind == "task.changes_requested":
                sent_back = True
                cause = text.strip() or cause
            elif kind == "review.rejected":
                reviewed = payload.get("attempt")
                if isinstance(reviewed, int) and not isinstance(reviewed, bool) and reviewed != previous:
                    continue
                sent_back = True
                note = payload.get("comment")
                comment = (note.strip() if isinstance(note, str) else "") or comment
                refs = payload.get("result_refs")
                attached += [ref for ref in refs if isinstance(ref, str)] if isinstance(refs, list) else []
        if not sent_back:
            return None
        submitted: list[str] = []
        for reviewer in dict.fromkeys(dep["task_id"] for dep in deps if dep["depends_on_id"] == task_id):
            row = conn.execute(
                "SELECT ref FROM team_events WHERE task_id=? AND type='result.submitted' AND seq>? AND seq<? "
                "ORDER BY seq DESC LIMIT 1", (reviewer, low, high)).fetchone()
            if row is not None and row["ref"]:
                submitted.append(row["ref"])
        result_refs: list[dict[str, Any]] = []
        for text in dict.fromkeys([*attached, *submitted]):
            try:
                ref = parse_reference(text, field="review_feedback.result_refs.result_ref")
            except EnvelopeError:
                continue
            if ref.scheme == "result" and len(result_refs) < MAX_REVIEW_RESULT_REFS:
                result_refs.append({"task_id": ref.task_id, "attempt": ref.attempt, "result_ref": ref.text})
        comment, cause = comment[:MAX_REVIEW_FEEDBACK_CHARS].rstrip(), cause[:MAX_REVIEW_FEEDBACK_CHARS].rstrip()
        if not comment and not cause and not result_refs:
            return None
        return {"comment": comment, "cause": cause, "result_refs": result_refs}

    @service_errors
    def get_context_v2(self, task_id: str, *, known_fingerprint: str | None = None,
                       after: int = 0) -> dict[str, Any]:
        """Return the unchanged v1 task envelope plus the complete release context.

        ``after`` is a consistency cursor only: it must not be ahead of the event
        head observed at the start of this read. This method neither reads nor
        acknowledges events. The fingerprint covers the envelope without
        ``events_after`` and the full release context, including provenance.
        """
        if not isinstance(task_id, str):
            raise _invalid("task_id", "task_id must be text")
        after = _integer("after", after, minimum=0)
        if known_fingerprint is not None and not (isinstance(known_fingerprint, str)
                                                   and _SHA256.fullmatch(known_fingerprint)):
            raise _invalid("known_fingerprint", "known_fingerprint must be 64 lowercase hex characters")
        tasks_service = self._tasks
        with tasks_service.store.db.connect() as conn:
            # Pin a WAL read snapshot before sampling the cursor and all context rows.
            conn.execute("BEGIN")
            head = self.store.event_head(conn=conn)
            if after > head:
                raise _invalid("after", "after cursor is ahead of the current event head", head=head)
            tasks, native = tasks_service._snapshot(conn)
            if task_id not in tasks:
                raise _missing("Task", task_id)
            task = tasks[task_id]
            legacy_edges = tasks_service.store.legacy_release_dependencies(conn=conn)
            group_task_ids = {item_id for item_id, item in tasks.items() if item["group_id"] == task["group_id"]}
            group_native = [edge for edge in native if edge["task_id"] in group_task_ids]
            group_legacy = [edge for edge in legacy_edges if edge["task_id"] in group_task_ids]
            states = tasks_service._states(tasks)
            group = tasks_service._group_or_missing(task["group_id"], conn)
            release_data = tasks_service._release_context(conn)
            release_statuses = tasks_service._status_map(tasks, native, release_data)
            context = self.store.task_context(task_id, conn=conn) or {}
            native_items: list[dict[str, Any]] = []
            own_native_items: list[dict[str, Any]] = []
            artifacts: list[str] = []
            for edge in group_native:
                prerequisite = edge["depends_on_id"]
                dependent_id = edge["task_id"]
                is_satisfied = graph.is_satisfied(edge["requires"], states.get(prerequisite))
                item = {"kind": "native", "task_id": prerequisite, "requires": edge["requires"],
                        "dependent_task_id": dependent_id,
                        "source_ref": "", "prerequisite": {"state": states.get(prerequisite),
                        "status": release_statuses.get(prerequisite)},
                        "satisfied": is_satisfied,
                        "reason": "native_requirement_satisfied" if is_satisfied else "native_requirement_unmet",
                        "evidence": []}
                latest = self.store.latest_result(prerequisite, conn=conn)
                if latest is not None:
                    item["result_ref"] = result_ref(prerequisite, latest["attempt"])
                    if latest["patch_sha256"]:
                        item["evidence"].append(blob_ref(latest["patch_sha256"]))
                        if dependent_id == task_id:
                            artifacts.append(blob_ref(latest["patch_sha256"]))
                native_items.append(item)
                if dependent_id == task_id:
                    own_native_items.append(item)
            legacy_items: list[dict[str, Any]] = []
            release_facts: dict[str, Any] = {}
            for edge in group_legacy:
                prerequisite = edge["depends_on_id"]
                dependent_id = edge["task_id"]
                facts = release_data["facts"].get(prerequisite, {})
                dependent_group = release_data["groups"].get(tasks[dependent_id]["group_id"], {})
                threshold = dependent_group.get("legacy_release_mode")
                satisfied, reason, evidence = release_policy.evaluate(threshold, facts)
                legacy_items.append({"kind": "legacy_release", "task_id": prerequisite,
                                     "dependent_task_id": dependent_id,
                                     "threshold": threshold, "source_ref": edge["source_ref"],
                                     "prerequisite": {"state": states.get(prerequisite),
                                     "status": release_statuses.get(prerequisite)},
                                     "satisfied": satisfied, "reason": reason, "evidence": evidence,
                                     "facts": tasks_service._release_facts_view(prerequisite, conn)})
                release_facts[prerequisite] = tasks_service._release_facts_view(prerequisite, conn)
                provenance = tasks_service.store.snapshot_provenance("task", prerequisite, conn=conn)
                if provenance:
                    release_facts[prerequisite]["provenance"] = provenance
            dependencies = native_items + legacy_items
            blockers = [edge for edge in dependencies
                        if edge.get("dependent_task_id") == task_id and not edge["satisfied"]]
            readiness = task["state"]
            if readiness == "open":
                readiness = "blocked" if blockers else "ready"
            group_provenance = tasks_service.store.snapshot_provenance("group", task["group_id"], conn=conn)
            task_provenance = tasks_service.store.snapshot_provenance("task", task_id, conn=conn)
            gate = task["gate"] or group.get("default_gate", [])
            envelope_data = {
                "task_id": task_id, "group_id": task["group_id"], "revision": task["revision"],
                "attempt": task["attempt"], "assignee": task["assignee"] or None,
                "status": graph.effective_status(task_id, states, native),
                "objective": task["objective"] or task["title"],
                "depends_on": [{"task_id": edge["depends_on_id"], "requires": edge["requires"],
                                "status": graph.effective_status(edge["depends_on_id"], states, native),
                                **({"result_ref": result_ref(edge["depends_on_id"], latest["attempt"])}
                                   if (latest := self.store.latest_result(edge["depends_on_id"], conn=conn)) else {})}
                               for edge in native if edge["task_id"] == task_id],
                "artifact_refs": artifacts,
                "context_refs": context.get("context_refs", []), "file_scope": task["file_scope"],
                "constraints": context.get("constraints", []), "gate": gate,
                "base_commit": context.get("base_commit", ""), "events_after": head,
            }
        try:
            envelope = build_task_envelope(**envelope_data)
        except EnvelopeError as error:
            raise _from_envelope_error(error) from None
        release_context = {
            "task_id": task_id, "group_id": task["group_id"],
            "legacy_release_mode": group.get("legacy_release_mode"),
            "group_policy": {"authorized": group["authorized"],
                             "lifecycle_state": group.get("lifecycle_state", "open"),
                             "revision": group.get("revision", 1),
                             "default_requires": group["default_requires"],
                             "default_gate": group.get("default_gate", []),
                             "legacy_release_mode": group.get("legacy_release_mode")},
            "readiness": readiness, "blockers": blockers, "dependencies": dependencies,
            "facts": release_facts,
            "provenance": {"task": task_provenance, "group": group_provenance},
        }
        fingerprint_data = {"task_envelope": {key: value for key, value in envelope.items()
                                               if key != "events_after"},
                            "release_context": release_context}
        fingerprint = hashlib.sha256(canonical_json(fingerprint_data)).hexdigest()
        if known_fingerprint == fingerprint:
            return {"unchanged": True, "fingerprint": fingerprint}
        return {"capabilities": ["release_dependencies/v1"], "task_envelope": envelope,
                "release_context": release_context, "fingerprint": fingerprint}

    # -------- blobs and artifacts --------
    @service_errors
    def put_blob(self, content: bytes, *, actor: str, media_type: str = "application/octet-stream",
                 expected_sha256: str | None = None) -> dict[str, Any]:
        """Store content by its sha256; returns ``{ref, sha256, size, media_type, created}``.

        The same content is stored once (``created`` is false the second time,
        and the first ``media_type`` stays). Errors: ``invalid_request`` (not
        bytes, too large, bad media type, or ``expected_sha256`` does not match).
        """
        actor = _text("actor", actor, maximum=100)
        if not isinstance(content, (bytes, bytearray, memoryview)):
            raise _invalid("content", "content must be bytes")
        content = bytes(content)
        limit = min(self.blob_max_bytes, HARD_MAX_BLOB_BYTES)
        if len(content) > limit:
            raise _invalid("content", f"The blob is {len(content)} bytes; the limit is {limit}", limit=limit)
        if not (isinstance(media_type, str) and len(media_type) <= 100 and _MEDIA_TYPE.fullmatch(media_type)):
            raise _invalid("media_type", f"media_type must be type/subtype in lowercase: {media_type!r}")
        sha256 = hashlib.sha256(content).hexdigest()
        if expected_sha256 is not None:
            expected = expected_sha256.removeprefix("sha256:") if isinstance(expected_sha256, str) else None
            if expected != sha256:
                raise _invalid("expected_sha256", "The content does not match expected_sha256", sha256=sha256)
        with self._tasks.store.transaction() as conn:
            row, created = self.store.put_blob(conn, content, actor=actor, media_type=media_type)
        return {"ref": blob_ref(sha256), "sha256": sha256, "size": row["size"], "media_type": row["media_type"],
                "created": created}

    @service_errors
    def get_artifact(self, ref: str, *, offset: int = 0, length: int = DEFAULT_READ_BYTES,
                     task_id: str | None = None) -> dict[str, Any]:
        """Read a range of a blob or a task report with the usual artifact fields.

        Text media types come back as UTF-8 when the selected bytes decode,
        otherwise as base64. Blob text ranges can end before a partial UTF-8
        character; report ranges always return the exact selected bytes.
        ``length`` is at most 1 MiB. A ``result:`` reference uses ``get_result``.
        Reports require ``task_id`` and a regular file of at most 1 MiB.
        Errors: ``not_found`` (missing task or artifact), ``invalid_request``
        (unsupported scheme, unsafe path or invalid range).
        """
        parsed = None
        if isinstance(ref, str) and (ref.startswith("report://") or "://" in ref or ref.startswith(("blob:", "rules@"))):
            try:
                parsed = parse_reference(ref, field="ref")
            except EnvelopeError as error:
                raise _from_envelope_error(error) from None
        elif isinstance(ref, str):
            _report_parts(ref)
        else:
            raise _invalid("ref", "ref must be text")
        if parsed is None or parsed.scheme == "report":
            return self._get_report(ref, parsed.report_id if parsed else ref, task_id, offset, length)
        if parsed.scheme == "result":
            raise _invalid("ref", "A result reference is read with get_result", ref=parsed.text)
        if not parsed.resolvable:
            raise _invalid("ref", f"The core does not resolve {parsed.scheme} references: read it with your own tools",
                           ref=parsed.text)
        offset = _integer("offset", offset, minimum=0)
        length = _integer("length", length, minimum=1, maximum=MAX_READ_BYTES)
        sha256 = parsed.sha256 or ""
        row = self.store.get_blob(sha256)
        if row is None:
            raise _missing("Blob", parsed.text)
        if offset > row["size"]:
            raise _invalid("offset", f"offset is past the end of the blob ({row['size']} bytes)", size=row["size"])
        try:
            data = self.store.read_blob(sha256, offset=offset, length=length)
        except FileNotFoundError:
            raise _missing("Blob", parsed.text) from None
        text = (_utf8_text(data, at_end=offset + len(data) >= row["size"])
                if _is_text(row["media_type"]) else None)
        if text is not None:
            data = text.encode("utf-8")
            encoding, content = "utf-8", text
        else:
            encoding, content = "base64", base64.b64encode(data).decode("ascii")
        return {"ref": parsed.text, "sha256": sha256, "size": row["size"], "media_type": row["media_type"],
                "offset": offset, "length": len(data), "encoding": encoding, "content": content,
                "eof": offset + len(data) >= row["size"]}

    def _get_report(self, ref: str, path: str, task_id: str | None, offset: int, length: int) -> dict[str, Any]:
        if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
            raise _invalid("task_id", "A valid task_id is required to read a report")
        offset = _integer("offset", offset, minimum=0)
        length = _integer("length", length, minimum=1, maximum=MAX_READ_BYTES)
        parts = _report_parts(path)
        with self._tasks.store.db.connect() as conn:
            task = self._task_or_missing(task_id, conn)
        executors = self._services.executors
        session = executors._stored_session(task_id)
        assignee = str(task.get("assignee") or "")
        assigned = assignee[len("executor:"):] if assignee.startswith("executor:") else ""
        # The executor that holds the task comes before the one it merely prefers.
        executor_id = (session or {}).get("executor_id") or assigned or task.get("preferred") or ""
        config = executors.registry.config.get("executors", {}) or {}
        declaration = config.get(executor_id, {}) if isinstance(config, Mapping) else {}
        if not isinstance(declaration, Mapping):
            declaration = {}
        catalog = getattr(self._services.system, "catalog", None)
        routing = getattr(catalog, "executor_routing", {}) or {}
        per_task = routing.get("task_workdirs", {}) if isinstance(routing, Mapping) else {}
        configured = (per_task.get(task_id) if isinstance(per_task, Mapping) else None) or declaration.get("workdir")
        if configured and ("\x00" in str(configured) or not Path(str(configured)).is_absolute()):
            raise _conflict("The configured work folder is not an existing absolute folder",
                            reason="workdir_invalid", executor_id=executor_id)
        root = Path(executors._workdir_key(task_id, declaration))
        if not root.name or (configured and ".." in Path(str(configured)).parts):
            raise _invalid("ref", "Configured work folder has an invalid component")
        try:
            # Ancestors are operator configuration. Resolve them once, then keep the
            # verified parent handle fixed while opening the task folder and report.
            try:
                parent = root.parent.resolve(strict=True)
            except (OSError, RuntimeError) as exc:     # a link loop: RuntimeError up to Python 3.12, OSError later
                if isinstance(exc, OSError) and exc.errno != errno.ELOOP and getattr(exc, "winerror", None) != 1921:
                    raise
                raise _invalid("ref", "Report parent contains a link loop") from None
            parent_stat = os.stat(parent, follow_symlinks=False)
            if not stat.S_ISDIR(parent_stat.st_mode):
                raise _invalid("ref", "Report parent is not a directory")
            identity = parent_stat.st_dev, parent_stat.st_ino
            opener = _open_windows_report if os.name == "nt" else _open_posix_report
            with opener(root, parent, identity, parts) as stream:
                size = os.fstat(stream.fileno()).st_size
                if size > MAX_REPORT_FILE_BYTES:
                    raise _invalid("ref", "Report exceeds the 1 MiB file limit", limit=MAX_REPORT_FILE_BYTES)
                if offset > size:
                    raise _invalid("offset", f"offset is past the end of the report ({size} bytes)", size=size)
                data = stream.read(MAX_REPORT_FILE_BYTES + 1)
                final_size = os.fstat(stream.fileno()).st_size
                if len(data) > MAX_REPORT_FILE_BYTES or final_size > MAX_REPORT_FILE_BYTES:
                    raise _invalid("ref", "Report exceeds the 1 MiB file limit", limit=MAX_REPORT_FILE_BYTES)
                if final_size != size:
                    raise _missing("Report", ref)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                raise _invalid("ref", "Report path contains a link or an invalid file type") from None
            raise _missing("Report", ref) from None
        if len(data) != size:
            raise _missing("Report", ref)
        media_type = mimetypes.guess_type(parts[-1])[0] or "application/octet-stream"
        piece = data[offset:offset + length]
        if _is_text(media_type):
            try:
                content = piece.decode("utf-8")
                encoding = "utf-8"
            except UnicodeDecodeError:
                encoding, content = "base64", base64.b64encode(piece).decode("ascii")
        else:
            encoding, content = "base64", base64.b64encode(piece).decode("ascii")
        return {"ref": ref, "sha256": hashlib.sha256(data).hexdigest(), "size": size, "media_type": media_type,
                "offset": offset, "length": len(piece), "encoding": encoding, "content": content,
                "eof": offset + len(piece) >= size}

    # -------- results --------
    @service_errors
    def submit_result(self, task_id: str, result: Mapping[str, Any], *, actor: str) -> dict[str, Any]:
        """Store the result of the current attempt and submit the task; returns ``{result, duplicate, task}``.

        The task must be ``running`` and ``actor`` its assignee, as for
        ``submit``. Result and transition commit together; events
        ``task.submitted`` and ``result.submitted`` (and ``task.accepted`` for an activity, which needs no
        review). The same task, attempt and
        patch with the same content returns the stored result with
        ``duplicate`` true and writes nothing.
        Errors: ``not_found``, ``invalid_request`` (format, limits, a patch
        blob that does not exist), ``invalid_state`` (status, not the assignee,
        or other content for the same key).
        """
        actor = _text("actor", actor, maximum=100)
        with self._tasks.store.transaction() as conn:
            response, refresh = self._submit_result(conn, task_id, result, actor=actor)
        if refresh:
            # The attempt is over and committed: measure its context and compact it if needed.
            self._refresh_after_attempt(task_id)
        return response

    def _submit_result(self, conn: sqlite3.Connection, task_id: str, result: Mapping[str, Any], *, actor: str,
                       require_activity: bool = False, return_view: bool = True) -> tuple[dict[str, Any], bool]:
        """Submit within the caller's transaction and report whether a committed result needs context refresh."""
        if require_activity:
            task = self._tasks.store.get_task(task_id, conn=conn)
            if task is None:
                raise _missing("Activity", task_id)
            if task["kind"] != "activity":
                raise _invalid("activity_id", f"{task_id} is not an activity", task_id=task_id)
        else:
            task = self._task_or_missing(task_id, conn)
        attempt = task["attempt"]
        if attempt < 1:
            raise _conflict(f"Cannot submit a result for {task_id}: it was never started", task_id=task_id,
                            status=task["state"])
        try:
            validated = validate_task_result(result, task_id=task_id, attempt=attempt, agent=actor)
        except EnvelopeError as error:
            raise _from_envelope_error(error) from None
        encoded = canonical_json(validated).decode("utf-8")
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        patch = patch_sha256(validated)
        ref = result_ref(task_id, attempt)
        stored = self.store.find_result(task_id, attempt, patch, conn=conn)
        if stored is not None:
            if stored["result_sha256"] != digest:
                raise _conflict(f"Attempt {attempt} of {task_id} already has a result with other content",
                                task_id=task_id, attempt=attempt, ref=ref)
            view = self._tasks._task_view(task_id, conn) if return_view else None
            return {"result": self._result_view(stored), "duplicate": True, "task": view}, False
        blob = self.store.get_blob(patch, conn=conn) if patch else None
        if patch and blob is None:
            raise _invalid("patch.blob", f"Unknown patch blob sha256:{patch}; store it with put_blob first")
        # The single transition function checks the status and the assignee.
        activity = task.get("kind") == "activity"
        submitted = self._tasks._apply(conn, task_id, "submit", actor=actor, auto_accept=False,
                                       _return_read=activity)
        try:
            row = self.store.insert_result(conn, task_id=task_id, attempt=attempt, agent=actor,
                                           result_json=encoded, result_sha256=digest, patch_sha256=patch)
        except sqlite3.IntegrityError:
            raise _conflict(f"Attempt {attempt} of {task_id} already has a result", task_id=task_id,
                            attempt=attempt, ref=ref) from None
        payload: dict[str, Any] = {"attempt": attempt, "result_ref": ref,
                                   "files_count": len(validated["patch"]["files"]) if patch else 0}
        if blob is not None:
            payload.update(patch_blob=blob_ref(patch), patch_size=blob["size"])
        self._tasks.store.append_event(conn, "result.submitted", actor=actor, group_id=task["group_id"],
                                       task_id=task_id, ref=ref, payload=payload)
        if activity:
            # An activity needs no review: with its result stored, submitting it closes it (task.accepted).
            view = self._tasks._accept_activity(conn, task_id, actor, _initial_read=submitted)
        else:
            view = submitted
        return {"result": self._result_view(row), "duplicate": False, "task": view}, True

    @service_errors
    def get_result(self, ref_or_task_id: str, *, attempt: int | None = None) -> dict[str, Any]:
        """A task result by ``result://<task_id>/<attempt>`` or by task id (latest attempt unless ``attempt``).

        Errors: ``not_found``, ``invalid_request`` (a reference that is not a
        result, or a reference together with ``attempt``).
        """
        if isinstance(ref_or_task_id, str) and ":" in ref_or_task_id:
            try:
                parsed = parse_reference(ref_or_task_id, field="ref")
            except EnvelopeError as error:
                raise _from_envelope_error(error) from None
            if parsed.scheme != "result":
                raise _invalid("ref", f"Not a result reference: {ref_or_task_id!r}")
            if attempt is not None:
                raise _invalid("attempt", "The attempt goes in the reference, not beside it")
            task_id, attempt = parsed.task_id or "", parsed.attempt
        else:
            task_id = ref_or_task_id
            if attempt is not None:
                attempt = _integer("attempt", attempt, minimum=1)
        with self._tasks.store.db.connect() as conn:
            self._task_or_missing(task_id, conn)
            rows = self.store.results(task_id, attempt=attempt, conn=conn)
        if not rows:
            raise _missing("Result", result_ref(task_id, attempt) if attempt else task_id)
        return self._result_view(rows[0])

    @service_errors
    def list_results(self, task_id: str, *, latest_only: bool = False) -> list[dict[str, Any]]:
        """Summaries and references, newest first; optionally read only the latest attempt's result.

        Errors: ``not_found``.
        """
        with self._tasks.store.db.connect() as conn:
            self._task_or_missing(task_id, conn)
            if latest_only:
                attempt = conn.execute("SELECT MAX(attempt) FROM task_results WHERE task_id=?", (task_id,)).fetchone()[0]
                rows = self.store.results(task_id, attempt=attempt, conn=conn)[:1] if attempt is not None else []
            else:
                rows = self.store.results(task_id, conn=conn)
        summaries = []
        for row in rows:
            result = row["result"]
            summaries.append({
                "ref": result_ref(row["task_id"], row["attempt"]), "task_id": row["task_id"],
                "attempt": row["attempt"], "agent": row["agent"], "summary": result["summary"],
                "patch_blob": blob_ref(row["patch_sha256"]) if row["patch_sha256"] else None,
                "files_count": len(result["patch"]["files"]) if result.get("patch") else 0,
                "result_sha256": row["result_sha256"], "created_at": row["created_at"],
            })
        return summaries

    # -------- a result recovered with a person's approval (ORQ-T69) --------
    def _check_recoverable(self, task: Mapping[str, Any], conn: sqlite3.Connection) -> None:
        """A recovered result goes only to a paused task whose current attempt ended without a result."""
        task_id, state = task["id"], task["state"]
        if state != "paused":
            raise _conflict(f"Only a paused task takes a recovered result; {task_id} is {state}", reason="not_paused",
                            task_id=task_id, status=state)
        if task["attempt"] < 1 or not task["assignee"]:
            raise _conflict(f"{task_id} has no attempt of an executor to recover", reason="no_attempt",
                            task_id=task_id, status=state)
        if self.store.results(task_id, attempt=task["attempt"], conn=conn):
            raise _conflict(f"Attempt {task['attempt']} of {task_id} already has a result", reason="already_recorded",
                            task_id=task_id, status=state, ref=result_ref(task_id, task["attempt"]))

    @service_errors
    def request_recovered_result(self, task_id: str, result: Mapping[str, Any] | None = None, *,
                                 source: str) -> dict[str, Any]:
        """Ask a person to record a result its executor produced and the framework did not; nothing is recorded yet.

        The task must be ``paused`` and its current attempt must have no result. ``source`` says where the result
        comes from: ``rejected:<attempt>`` takes the envelope kept when ``submit_result`` refused it (then
        ``result`` is not given), any other short note goes with the ``result`` given. The result is repaired only
        in length (``split_overlong_texts``), validated whole as the executor's (``agent`` is the assignee) and
        checked for secrets: one found refuses the request. The candidate is kept in
        ``<data_dir>/recovered-results/<task_id>/<attempt>.json`` and a ``result_recover`` approval is created for
        its SHA-256. There is no actor: whoever asks, only a person decides, in «Aprobaciones».
        Returns ``{approval_id, task_id, attempt, executor, sha256, notes, message}``.
        Errors: ``not_found`` (task, kept envelope), ``invalid_request`` (source, result, limits, a secret),
        ``invalid_state`` (the task is not paused, has no attempt, or its attempt already has a result).
        """
        if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
            raise _invalid("task_id", f"Invalid task_id: {task_id!r}")
        source = _text("source", source, maximum=MAX_RECOVERY_SOURCE_CHARS)
        found = secret_types_in(source, (task_id,))        # the source goes into the approval and the record
        if found:
            raise _invalid("source", "The source holds text that looks like a secret; it is not kept",
                           reason="secret_found", secret_types=found)
        with self._tasks.store.db.connect() as conn:
            task = self._task_or_missing(task_id, conn)
            self._check_recoverable(task, conn)
        attempt, executor = task["attempt"], task["assignee"]
        data_dir = self._services.settings.data_dir
        kept = _REJECTED_SOURCE.fullmatch(source)
        if kept:
            if result is not None:
                raise _invalid("result", "A rejected:<attempt> source is the kept envelope; give no result beside it")
            if int(kept.group(1)) != attempt:
                raise _invalid("source", f"{task_id} is at attempt {attempt}: its source is rejected:{attempt}",
                               attempt=attempt)
            try:
                result = json.loads(result_file(data_dir, REJECTED_RESULTS_DIR, task_id, attempt).read_bytes())
            except FileNotFoundError:
                raise _missing("Rejected result", f"rejected://{task_id}/{attempt}") from None
            except (OSError, ValueError):
                raise _invalid("source", f"The kept envelope rejected://{task_id}/{attempt} cannot be read") from None
        elif result is None:
            raise _invalid("result", "Give the result, or the source rejected:<attempt> of a kept envelope")
        repaired, notes = split_overlong_texts(result)
        try:
            validated = validate_task_result(repaired, task_id=task_id, attempt=attempt, agent=executor)
        except EnvelopeError as error:
            raise _from_envelope_error(error) from None
        patch = patch_sha256(validated)
        if patch and self.store.get_blob(patch) is None:
            raise _invalid("patch.blob", f"Unknown patch blob sha256:{patch}; store it with put_blob first")
        content = canonical_json(validated)
        found = secret_types_in(content.decode("utf-8"), (task_id, executor))
        if found:
            raise _invalid("result", "The result holds text that looks like a secret; it is not kept",
                           reason="secret_found", secret_types=found)
        digest = hashlib.sha256(content).hexdigest()
        try:
            _write_file(result_file(data_dir, RECOVERED_RESULTS_DIR, task_id, attempt), content, root=data_dir)
        except ValueError:
            raise _invalid("task_id", f"{task_id} has no safe folder in the framework's store") from None
        approval = self._services.user_approvals.request(
            kind=RECOVER_APPROVAL_KIND, destination={"task_id": task_id, "attempt": attempt},
            location=_recovery_location(source, executor, validated["summary"]), sha256=digest)
        return {"approval_id": approval["id"], "task_id": task_id, "attempt": attempt, "executor": executor,
                "sha256": digest, "notes": notes, "message": RECOVER_MESSAGE}

    @service_errors
    def submit_recovered_result(self, task_id: str, *, approval_id: str) -> dict[str, Any]:
        """Record the recovered result a person approved, for the same attempt, and submit the task.

        Spends the one-use ``result_recover`` approval (``user_approvals.consume``) for this task, attempt and the
        SHA-256 of the kept candidate: one not approved, for another task or content, or already spent is refused
        and nothing changes. The result keeps ``agent`` = the executor that produced it; the task goes from
        ``paused`` to ``submitted`` in the same transaction as the result, with ``result.recovered`` saying who
        approved it (``recovered_by``, from the decision event), where it came from (``recovered_from``) and the
        ``approval_id``. Returns ``{result, duplicate, task, approval_id, recovered_by, recovered_from}``.
        Errors: ``not_found`` (task, approval, candidate), ``invalid_request``, ``invalid_state``.
        """
        if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
            raise _invalid("task_id", f"Invalid task_id: {task_id!r}")
        approval_id = _text("approval_id", approval_id, maximum=100)
        approvals = self._services.user_approvals
        item = approvals.peek(approval_id)
        if item is None or item.get("kind") != RECOVER_APPROVAL_KIND:
            raise _missing("Approval", approval_id)
        with self._tasks.store.db.connect() as conn:
            task = self._task_or_missing(task_id, conn)
            self._check_recoverable(task, conn)
            decision = conn.execute(
                "SELECT actor FROM team_events WHERE type='user_approval.decided' AND ref=? ORDER BY seq DESC LIMIT 1",
                (approval_id,)).fetchone()
        if item.get("state") != "approved":
            raise _conflict(f"Approval {approval_id} is {item.get('state')}; a person approves it in Approvals",
                            reason="approval_not_approved", approval_id=approval_id, state=item.get("state"))
        attempt, executor = task["attempt"], task["assignee"]
        destination = {"task_id": task_id, "attempt": attempt}
        try:
            content = result_file(self._services.settings.data_dir, RECOVERED_RESULTS_DIR, task_id, attempt).read_bytes()
        except FileNotFoundError:
            raise _missing("Recovered result", f"{task_id}/{attempt}") from None
        except ValueError:
            raise _invalid("task_id", f"{task_id} cannot name a folder of the store") from None
        digest = hashlib.sha256(content).hexdigest()
        if item.get("destination") != destination or not hmac.compare_digest(str(item.get("sha256")), digest):
            raise _conflict(f"Approval {approval_id} is for another task, attempt or content",
                            reason="approval_mismatch", approval_id=approval_id)
        recovered_by = str(decision["actor"]) if decision is not None else ""
        if not recovered_by or recovered_by.startswith(NOT_APPROVERS):
            raise _conflict(f"Approval {approval_id} was not decided by a person", reason="approval_not_approved",
                            approval_id=approval_id)
        try:
            validated = validate_task_result(json.loads(content), task_id=task_id, attempt=attempt, agent=executor)
        except EnvelopeError as error:
            raise _from_envelope_error(error) from None
        except ValueError:
            raise _invalid("result", "The kept candidate is not JSON") from None
        if canonical_json(validated) != content:
            raise _invalid("result", "The kept candidate is not the validated result")
        patch = patch_sha256(validated)
        if patch and self.store.get_blob(patch) is None:
            raise _invalid("patch.blob", f"Unknown patch blob sha256:{patch}; store it with put_blob first")
        location = item.get("location") if isinstance(item.get("location"), dict) else {}
        recovered_from = str(location.get("source") or "")
        if not approvals.consume(approval_id, sha256=digest, destination=destination):
            raise _conflict(f"Approval {approval_id} cannot be used", reason="approval_not_consumable",
                            approval_id=approval_id)
        ref = result_ref(task_id, attempt)
        with self._tasks.store.transaction() as conn:
            task = self._task_or_missing(task_id, conn)
            self._check_recoverable(task, conn)
            if task["attempt"] != attempt or task["assignee"] != executor:
                raise _conflict(f"{task_id} changed while its result was recovered", reason="task_changed",
                                task_id=task_id)
            blob = self.store.get_blob(patch, conn=conn) if patch else None
            # The single transition function, with the one action only this path may use.
            view = self._tasks._apply(conn, task_id, "submit_recovered", actor=recovered_by, cause="result_recovered",
                                      payload={"approval_id": approval_id}, auto_accept=False, recovery=True)
            row = self.store.insert_result(conn, task_id=task_id, attempt=attempt, agent=executor,
                                           result_json=content.decode("utf-8"), result_sha256=digest,
                                           patch_sha256=patch)
            payload: dict[str, Any] = {"attempt": attempt, "result_ref": ref, "agent": executor,
                                       "recovered_by": recovered_by, "recovered_from": recovered_from,
                                       "approval_id": approval_id,
                                       "files_count": len(validated["patch"]["files"]) if patch else 0}
            if blob is not None:
                payload.update(patch_blob=blob_ref(patch), patch_size=blob["size"])
            self._tasks.store.append_event(conn, RECOVERED_EVENT, actor=recovered_by, group_id=task["group_id"],
                                           task_id=task_id, ref=ref, payload=payload)
            if task.get("kind") == "activity":
                view = self._tasks._accept_activity(conn, task_id, recovered_by)   # as submit_result does
        self._refresh_after_attempt(task_id)
        return {"result": self._result_view(row), "duplicate": False, "task": view, "approval_id": approval_id,
                "recovered_by": recovered_by, "recovered_from": recovered_from}

    # -------- cursors --------
    @service_errors
    def get_cursor(self, consumer: str, *, scope: str = "") -> dict[str, Any]:
        """``{consumer, scope, seq, head}``; a consumer without a cursor is at 0.

        ``scope`` is ``""`` (the whole team), ``group:<id>`` or ``task:<id>``.
        Errors: ``invalid_request``.
        """
        consumer, scope = _consumer(consumer), _scope(scope)
        with self._tasks.store.db.connect() as conn:
            return self._cursor_view(consumer, scope, conn)

    @service_errors
    def read_events(self, consumer: str, *, scope: str = "", types: Iterable[str] | None = None,
                    assigned_to_me: bool = False, limit: int = 100) -> dict[str, Any]:
        """Events after the consumer's cursor within ``scope``: ``{events, cursor, head, has_more}``.

        Does not move the cursor: acknowledge with ``ack_events``, usually with
        the ``seq`` of the last event handled. ``types`` keeps only those event
        types and ``assigned_to_me`` only the events of tasks currently assigned
        to ``consumer``; ``limit`` (1..1000) counts the events returned.
        ``has_more`` is true when more events of the scope follow the last one
        returned. Errors: ``invalid_request``.
        """
        consumer, scope = _consumer(consumer), _scope(scope)
        limit = _integer("limit", limit, minimum=1, maximum=MAX_READ_EVENTS)
        wanted: set[str] | None = None
        if types is not None:
            if isinstance(types, (str, bytes)) or not isinstance(types, Iterable):
                raise _invalid("types", "types must be a list")
            wanted = {_text("types", item, maximum=MAX_EVENT_TYPE_CHARS) for item in types}
        if not isinstance(assigned_to_me, bool):
            raise _invalid("assigned_to_me", "assigned_to_me must be true or false")
        kind, _, identifier = scope.partition(":")
        where = {"group_id": identifier if kind == "group" else None, "task_id": identifier if kind == "task" else None}
        tasks = self._tasks.store
        with tasks.db.connect() as conn:
            cursor = self.store.get_cursor(consumer, scope, conn=conn)
            head = self.store.event_head(conn=conn)
            mine = {task["id"] for task in tasks.list_tasks(assignee=consumer, conn=conn)} if assigned_to_me else set()
            events: list[dict[str, Any]] = []
            after, has_more = cursor, False
            # Filters apply after reading, so the log is read in batches until ``limit`` events match.
            while True:
                batch = tasks.events(after=after, limit=_EVENT_BATCH, conn=conn, **where)
                for event in batch:
                    if len(events) == limit:
                        has_more = True
                        break
                    after = event["seq"]
                    if (wanted is None or event["type"] in wanted) and (not assigned_to_me or event["task_id"] in mine):
                        events.append(event)
                if has_more or len(batch) < _EVENT_BATCH:
                    break
            if not has_more and len(events) == limit:
                has_more = bool(tasks.events(after=after, limit=1, conn=conn, **where))
        return {"events": events, "cursor": cursor, "head": head, "has_more": has_more}

    @service_errors
    def ack_events(self, consumer: str, seq: int, *, scope: str = "") -> dict[str, Any]:
        """Move the cursor to ``seq`` (never backwards); returns the same shape as ``get_cursor``.

        Errors: ``invalid_request`` (``seq`` is not an integer >= 0 or is past the head of the log).
        """
        consumer, scope = _consumer(consumer), _scope(scope)
        seq = _integer("seq", seq, minimum=0)
        with self._tasks.store.transaction() as conn:
            head = self.store.event_head(conn=conn)
            if seq > head:
                raise _invalid("seq", f"seq {seq} is past the head of the event log ({head})", head=head)
            self.store.set_cursor(conn, consumer, scope, seq)
            return self._cursor_view(consumer, scope, conn)

    # -------- context snapshots (CMP-T05) --------
    # A snapshot summarizes the older context of a scope (``task:<id>`` or ``group:<id>``) and is read together with
    # the events after its cursor (``multiagent.context.snapshot``, contract CMP-T01 section 9). It exists only
    # while the ``tasks`` context profile (``context_profiles.assignments.tasks``) is enabled; without it nothing
    # here changes what an agent reads. The pure rules live in ``multiagent.context.snapshot``.
    def _task_context_settings(self) -> ContextSettings | None:
        """The enabled context profile of tasks, or ``None`` (compaction off)."""
        catalog = getattr(self._services.system, "catalog", None)
        settings = context_settings_for_tasks(catalog) if catalog is not None else None
        return settings if settings is not None and settings.enabled else None

    def _snapshot_scope(self, task_id: Any, scope: Any) -> str:
        """The validated scope of a context snapshot: ``task:<id>`` (default) or ``group:<id>``."""
        if not isinstance(task_id, str):
            raise _invalid("task_id", "task_id must be text")
        text = f"task:{task_id}" if scope is None else _scope(scope)
        try:
            split_scope(text)
        except ValueError as error:
            raise _invalid("scope", str(error)) from None
        return text

    def _results_ascending(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """One result view per attempt (the latest stored), oldest attempt first."""
        seen: set[int] = set()
        views: list[dict[str, Any]] = []
        for row in rows:                      # the store lists the latest attempt first
            if row["attempt"] not in seen:
                seen.add(row["attempt"])
                views.append(self._result_view(row))
        return views[::-1]

    def _load_scope(self, scope: str, reader_id: str) -> tuple[dict[str, Any], list[ScopeTask]]:
        """The reader task and the tasks of the scope, with the envelopes of the ones that read the snapshot.

        A task reads it while it is not terminal (and the reader whatever its state). A task whose envelope cannot be
        built is left without one (it keeps nothing literal and is not linked), except the reader, whose error is raised.
        """
        kind, identifier = split_scope(scope)
        with self._tasks.store.db.connect() as conn:
            reader = self._task_or_missing(reader_id, conn)
            if kind == "task":
                if identifier != reader_id:
                    raise _invalid("scope", f"scope {scope} does not name task {reader_id}")
                rows = [reader]
            else:
                if reader["group_id"] != identifier:
                    raise _invalid("scope", f"Task {reader_id} does not belong to group {identifier}")
                rows = self._tasks.store.list_tasks(group_id=identifier, conn=conn)
            results = {row["id"]: self._results_ascending(self.store.results(row["id"], conn=conn)) for row in rows}
        tasks: list[ScopeTask] = []
        for row in rows:
            envelope = None
            if row["id"] == reader_id or row["state"] not in TERMINAL_STATES:
                try:
                    envelope = self.get_envelope(row["id"])
                except ServiceError:
                    if row["id"] == reader_id:
                        raise
            tasks.append(ScopeTask(row["id"], row["state"], envelope, tuple(results[row["id"]]), row["group_id"]))
        return reader, tasks

    def _scope_events(self, scope: str) -> list[dict[str, Any]]:
        """Every team event of the scope in ``seq`` order."""
        kind, identifier = split_scope(scope)
        where = {"group_id": identifier if kind == "group" else None, "task_id": identifier if kind == "task" else None}
        events: list[dict[str, Any]] = []
        after = 0
        with self._tasks.store.db.connect() as conn:
            while True:
                batch = self._tasks.store.events(after=after, limit=_EVENT_BATCH, conn=conn, **where)
                events.extend(batch)
                if len(batch) < _EVENT_BATCH:
                    return events
                after = batch[-1]["seq"]

    def _read_snapshot(self, ref: Any) -> Snapshot | None:
        """The stored snapshot a ``blob:`` reference names, checked against its hash; ``None`` if it is gone or damaged."""
        try:
            sha256 = parse_reference(ref, field="summary_ref").sha256 or ""
            return parse_snapshot(self.store.read_blob(sha256), ref_sha256=sha256)
        except (EnvelopeError, SnapshotError, OSError):
            return None

    def _latest_snapshot(self, scope: str, events: list[dict[str, Any]]) -> Snapshot | None:
        """The newest intact snapshot of the scope, found through its ``context_compacted`` events."""
        for event in reversed(events):
            payload = event.get("payload") or {}
            if event["type"] != EVENT_CONTEXT_COMPACTED or payload.get("snapshot_scope") != scope:
                continue
            snapshot = self._read_snapshot(payload.get("summary_ref"))
            if snapshot is not None and snapshot.scope == scope:
                return snapshot
        return None

    def _references(self, task: ScopeTask, keep_recent: int) -> list[Any]:
        """What a context preparation resolves besides the envelope: the results of the dependencies and the
        ``result://`` context references, and the last results of the task itself."""
        assert task.envelope is not None
        refs = [item["result_ref"] for item in task.envelope["depends_on"] if item.get("result_ref")]
        refs += [ref for ref in task.envelope["context_refs"] if ref.startswith("result://")]
        resolved: dict[str, Any] = {}
        for ref in dict.fromkeys(refs):
            try:
                resolved[ref] = self.get_result(ref)
            except ServiceError:
                continue
        for result in task.results[-max(1, keep_recent):]:
            resolved.setdefault(result["ref"], result)
        return list(resolved.values())

    def _context_window(self, settings: ContextSettings, model_id: str | None) -> tuple[str, dict[str, Any] | None]:
        """The window to measure against: ``tasks.window_tokens`` of the profile, else the requested model's."""
        if settings.tasks_window_tokens is not None:
            return model_id or "tasks.window_tokens", {
                "tokens": settings.tasks_window_tokens, "provenance": "runtime_setting",
                "source": f"context profile {settings.profile_id!r}: tasks.window_tokens"}
        catalog = getattr(self._services.system, "catalog", None)
        if model_id and catalog is not None:
            return model_id, catalog.context_window(model_id)
        return model_id or "unknown", None

    def _append_context_event(self, task: Mapping[str, Any], event_type: str, payload: dict[str, Any], *,
                              ref: str = "") -> None:
        with self._tasks.store.transaction() as conn:
            self._tasks.store.append_event(conn, event_type, actor=CONTEXT_ACTOR, group_id=task["group_id"],
                                           task_id=task["id"], ref=ref, payload=payload)

    def _record_skipped(self, task: Mapping[str, Any], ids: Mapping[str, Any], reason: str, detail: str | None, *,
                        result=None, issues: Iterable[ValidationIssue] = ()) -> dict[str, Any]:
        payload = skipped_payload(ids, reason=reason, detail=detail, result=result, issues=tuple(issues))
        try:
            self._append_context_event(task, EVENT_CONTEXT_COMPACTION_SKIPPED, payload)
        except Exception:
            _logger.warning("Could not record a context_compaction_skipped for %s", task["id"], exc_info=True)
        return {"action": "skipped", "reason": payload["reason"], "detail": payload.get("detail")}

    def _is_snapshot_of(self, ref: str, scope: str) -> bool:
        """Whether a context reference is a stored snapshot of this scope (the one a new snapshot replaces)."""
        try:
            parsed = parse_reference(ref)
            row = self.store.get_blob(parsed.sha256 or "") if parsed.scheme == "blob" else None
            if row is None or row["media_type"] != SNAPSHOT_MEDIA_TYPE:
                return False
            return json.loads(self.store.read_blob(row["sha256"]).decode("utf-8")).get("scope") == scope
        except (EnvelopeError, OSError, ValueError, AttributeError):
            return False

    def _link_snapshot(self, scope: str, tasks: list[ScopeTask], ref: str) -> tuple[list[str], list[str]]:
        """Put ``ref`` in the ``context_refs`` of the tasks of the scope that can still change, in place of the
        snapshot of the scope they had. Frozen tasks are left alone. Returns ``(linked, unlinked)``: ``unlinked``
        are the tasks whose 20 references are taken or that froze meanwhile."""
        linked: list[str] = []
        unlinked: list[str] = []
        for task in tasks:
            if task.frozen or task.envelope is None:      # frozen, or without an envelope (see ``_load_scope``)
                continue
            for attempt in range(3):
                try:
                    revision = self.get_envelope(task.task_id)["revision"]
                    self.set_task_context(task.task_id, actor=CONTEXT_ACTOR, context_refs=[ref],
                                          expected_revision=revision, _snapshot_scope=scope)
                except ServiceError as exc:
                    if exc.details.get("expected_revision") is not None and attempt < 2:
                        continue
                    unlinked.append(task.task_id)
                else:
                    linked.append(task.task_id)
                break
        return linked, unlinked

    def _compact_scope(self, scope: str, reader: Mapping[str, Any], tasks: list[ScopeTask],
                       events: list[dict[str, Any]], previous: Snapshot | None,
                       settings: ContextSettings) -> dict[str, Any]:
        """Summarize what is old in the scope, store it as a snapshot and link it (or say why not)."""
        plan = plan_snapshot(scope=scope, tasks=tasks, events=events, previous=previous,
                             keep_recent=settings.keep_recent)
        ids = event_ids(snapshot_scope=scope, task_id=reader["id"], attempt=reader["attempt"], cursor=plan.cursor)
        if not plan.sources:
            if previous is not None:
                return {"action": "none", "reason": "up_to_date", "detail": plan.detail}
            return self._record_skipped(reader, ids, "no_reduction", plan.detail)
        policy = SummaryPolicy.from_profile(settings.summary)
        if plan.tokens_before * policy.max_ratio < minimum_summary_tokens():
            return self._record_skipped(
                reader, ids, "no_reduction",
                f"the {plan.tokens_before} tokens that could be replaced cannot shrink to {policy.max_ratio:.0%} "
                f"as the smallest valid summary needs {minimum_summary_tokens()}")
        result = summarize_context(
            router=self._services.system.engine.router, sources=plan.sources, pinned=plan.pinned,
            previous=plan.previous, access=_TASK_SUMMARY_ACCESS, policy=policy, scope=scope,
            cursor={"kind": "event_seq", "value": plan.cursor})
        if not result.ok:
            return self._record_skipped(reader, ids, result.reason or "validation_failed", result.detail, result=result)
        raw = snapshot_bytes(snapshot_document(plan, result))
        snapshot = parse_snapshot(raw)
        # The pinned items must reach the readers untouched: check them in the packages they will get.
        head = self.store.event_head()
        packages = {task.task_id: build_package(
            task=task, scope=scope, snapshot=snapshot, events=(), pending=pending_instruction(task, events),
            keep_recent=settings.keep_recent, head=head) for task in tasks if task.task_id in plan.pinned_names}
        problems = check_pinned_in_packages(plan, packages)
        if problems:
            return self._record_skipped(reader, ids, "validation_failed",
                                        "the pinned items would not reach the readers unchanged", result=result,
                                        issues=problems)
        stored = self.put_blob(raw, actor=CONTEXT_ACTOR, media_type=SNAPSHOT_MEDIA_TYPE)
        if stored["ref"] != snapshot.ref:
            raise RuntimeError("The stored context snapshot does not have the hash of the validated one")
        linked, unlinked = self._link_snapshot(scope, tasks, snapshot.ref)
        payload = compacted_payload(ids, plan, result, snapshot, linked=linked, unlinked=unlinked)
        self._append_context_event(reader, EVENT_CONTEXT_COMPACTED, payload, ref=snapshot.ref)
        return {"action": "compacted", "snapshot_ref": snapshot.ref, "cursor": plan.cursor,
                "tokens_before": result.tokens_before, "tokens_after": result.tokens_after,
                "linked": linked, "unlinked": unlinked}

    @service_errors
    def refresh_task_context(self, task_id: str, *, scope: str | None = None,
                             model_id: str | None = None) -> dict[str, Any]:
        """Measure the context of a task at the end of an attempt; warn, and at the threshold renew the snapshot.

        ``scope`` is ``task:<task_id>`` (default) or the ``group:<id>`` the task belongs to. The measure counts the
        envelope, the results the task reads, the snapshot and the events after its cursor, against
        ``tasks.window_tokens`` of the context profile or, without it, the window of ``model_id`` in the catalog; with
        no window there is no ratio (``window_unknown``). From ``warning_at`` it records a ``context_warning`` (once per
        attempt, level and model). From ``threshold`` it also summarizes what is old (a validated summary, made by a
        cheap local model) and stores it as a blob linked from the open tasks of the scope, recording
        ``context_compacted`` or, if nothing could be compacted, ``context_compaction_skipped``; the originals stay
        where they are. A problem inside the summary never fails the call. Returns what was done:
        ``{scope, enabled, action: none|warned|compacted|skipped, level, ratio, measure, ...}``.
        Without an enabled ``tasks`` context profile it does nothing (``enabled`` false).
        Errors: ``not_found``, ``invalid_request`` (scope).
        """
        scope_text = self._snapshot_scope(task_id, scope)
        if model_id is not None:
            model_id = _text("model_id", model_id, maximum=MAX_MODEL_ID_CHARS)
        settings = self._task_context_settings()
        if settings is None:
            with self._tasks.store.db.connect() as conn:
                self._task_or_missing(task_id, conn)
            return {"scope": scope_text, "enabled": False, "action": "none", "reason": "disabled"}
        reader, tasks = self._load_scope(scope_text, task_id)
        events = self._scope_events(scope_text)
        previous = self._latest_snapshot(scope_text, events)
        after = [event for event in events if event["seq"] > (previous.cursor if previous is not None else 0)]
        me = next(task for task in tasks if task.task_id == task_id)
        measure = measure_context(envelope=me.envelope or {}, references=self._references(me, settings.keep_recent),
                                  snapshot=previous, events=after)
        model, window = self._context_window(settings, model_id)
        estimate = estimate_context(model_id=model, estimated_tokens=measure.total, window=window, settings=settings)
        report: dict[str, Any] = {
            "scope": scope_text, "enabled": True, "action": "none", "level": estimate.level,
            "ratio": round(estimate.ratio, 4) if estimate.ratio is not None else None, "measure": measure.to_dict()}
        if estimate.level == LEVEL_OK:
            return report
        ids = event_ids(snapshot_scope=scope_text, task_id=task_id, attempt=reader["attempt"])
        if not warning_reported(events, snapshot_scope=scope_text, level=estimate.level, attempt=reader["attempt"],
                                model_id=estimate.model_id):
            self._append_context_event(reader, EVENT_CONTEXT_WARNING, warning_payload(ids, estimate, measure))
            report["action"] = "warned"
        if estimate.level != LEVEL_THRESHOLD:
            return report
        try:
            report.update(self._compact_scope(scope_text, reader, tasks, events, previous, settings))
        except Exception as error:
            _logger.warning("Context snapshot of %s failed; the originals stay in use", scope_text, exc_info=True)
            report.update(self._record_skipped(reader, ids, REASON_INTERNAL_ERROR,
                                               f"{type(error).__name__}: {error}"[:400]))
        return report

    def _refresh_after_attempt(self, task_id: str) -> None:
        """Called when an attempt ends (``submit_result``). Best effort: it never fails the submission."""
        try:
            if self._task_context_settings() is not None:
                self.refresh_task_context(task_id)
        except Exception:
            _logger.warning("Context refresh after the attempt of %s failed; continuing", task_id, exc_info=True)

    @service_errors
    def get_context_snapshot(self, scope: str) -> dict[str, Any] | None:
        """The newest intact snapshot of a scope (``task:<id>`` or ``group:<id>``), or ``None``.

        ``{ref, sha256, scope, cursor: {kind: event_seq, value}, summary_sha256, summary, tokens}``; the blob
        (``ref``) also holds the metadata (covered originals with their hashes, producer, validation, tokens) and is
        read with ``get_artifact``. It is returned whether or not the ``tasks`` context profile is enabled.
        Errors: ``not_found``, ``invalid_request`` (scope).
        """
        scope_text = self._snapshot_scope("", scope)
        kind, identifier = split_scope(scope_text)
        with self._tasks.store.db.connect() as conn:
            found = (self._tasks.store.get_task(identifier, conn=conn) if kind == "task"
                     else self._tasks.store.get_group(identifier, conn=conn))
        if found is None:
            raise _missing("Task" if kind == "task" else "Group", identifier)
        snapshot = self._latest_snapshot(scope_text, self._scope_events(scope_text))
        return snapshot.package_view() if snapshot is not None else None

    @service_errors
    def read_task_context(self, task_id: str, *, scope: str | None = None, limit: int = 100) -> dict[str, Any]:
        """What an agent reads to start or resume a task: ``multiagent.task_context/1``.

        The complete envelope (objective, constraints, gate, file scope, dependencies, base commit), the last
        results and the pending change request literally, the snapshot of the scope and the events after its cursor
        (``limit`` of them, ``has_more`` says if more follow; the events of the context machinery are left out),
        plus ``measure`` (tokens by part). Read the originals behind the snapshot with ``get_result`` and
        ``read_events``. With the ``tasks`` context profile off there is no snapshot and the events are all of them.
        Errors: ``not_found``, ``invalid_request`` (scope, limit).
        """
        limit = _integer("limit", limit, minimum=1, maximum=MAX_READ_EVENTS)
        scope_text = self._snapshot_scope(task_id, scope)
        settings = self._task_context_settings()
        keep = settings.keep_recent if settings is not None else 1
        reader, tasks = self._load_scope(scope_text, task_id)
        events = self._scope_events(scope_text)
        snapshot = self._latest_snapshot(scope_text, events) if settings is not None else None
        after = [event for event in events if event["seq"] > (snapshot.cursor if snapshot is not None else 0)]
        me = next(task for task in tasks if task.task_id == task_id)
        package = build_package(task=me, scope=scope_text, snapshot=snapshot, events=after,
                                pending=pending_instruction(me, events), keep_recent=keep,
                                head=self.store.event_head(), limit=limit)
        package["measure"] = measure_context(envelope=me.envelope or {}, references=self._references(me, keep),
                                             snapshot=snapshot, events=after).to_dict()
        return package
