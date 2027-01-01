# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Local registry of project folders selected via native desktop dialog (CAR-T01)."""
from __future__ import annotations

import hashlib
import json
import logging
import ntpath
import os
import re
import stat
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path, PurePath, PureWindowsPath
from typing import TYPE_CHECKING, Any, NamedTuple

from ..db.database import utcnow as _now
from ..gui import desktop_picker
from .errors import INVALID_REQUEST, INVALID_STATE, NOT_FOUND, ServiceError

if TYPE_CHECKING:
    from . import ApplicationServices

_logger = logging.getLogger(__name__)

FOLDERS_FILE = "carpetas-proyecto.json"
CHECK_TTL_SECONDS = 30.0     # GUI5-T47: how long the list reuses the check of a folder; choosing and launching never do


def _clock() -> float:
    return time.monotonic()


FOLDERS_SCHEMA = "maf.project-folders/1"
PERMISSION_READ = "read"
PERMISSION_WRITE = "write"
APPROVAL_KIND = "folder_write"

WARN_WIDE = "wide_folder"
WARN_CLOUD = "cloud_synced"
WARN_NO_GIT = "no_git_history"
WARN_FRAMEWORK = "framework_folder"
WARN_CONTAINS_FRAMEWORK = "contains_framework"
_FRAMEWORK_WARNINGS = frozenset({WARN_FRAMEWORK, WARN_CONTAINS_FRAMEWORK})
FRAMEWORK_WRITE_RISK = (
    "An agent with write access here can change the framework, its data or the GUI token. "
    "If you only need one project, register that folder instead."
)

# The dialog opens the real folder; a link or junction path (for example a home folder moved to another drive) is
# refused with this message, which tells the person what to do instead.
_LINK_MESSAGE = "Symbolic links and junctions are not allowed; choose the real folder instead"

_REPARSE_TAG_SYMLINK = getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C)
_REPARSE_TAG_MOUNT_POINT = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
_REPARSE_TAG_CLOUD_BASE = 0x9000001A
_REPARSE_TAG_CLOUD_MASK = 0xFFFF0FFF

_CLOUD_FOLDER_NAMES = frozenset({
    "onedrive",
    "dropbox",
    "google drive",
    "iclouddrive",
    "icloud drive",
    "box",
    "nextcloud",
})
_CLOUD_ENV_VARS = ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")
_WIDE_HOME_NAMES = ("Desktop", "Escritorio", "Documents", "Documentos", "Downloads", "Descargas")
_WINDOWS_DRIVE_REL = re.compile(r"^[A-Za-z]:(?![\\/])")
_WINDOWS_PREFIX = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")
_DEVICE_PREFIX = re.compile(r"^[\\/]{2}[?.][\\/](?:(?P<drive>[A-Za-z]:)|UNC(?=[\\/]))", re.IGNORECASE)


def _invalid_folder(reason: str, message: str, **details: Any) -> ServiceError:
    return ServiceError(INVALID_REQUEST, message, status=422, details={"reason": reason, **details})


def _conflict(reason: str, message: str, **details: Any) -> ServiceError:
    return ServiceError(INVALID_STATE, message, status=409, details={"reason": reason, **details})


def _not_found(folder_id: str) -> ServiceError:
    return ServiceError(NOT_FOUND, f"Project folder not found: {folder_id}", status=404, details={"folder_id": folder_id})


def _write_digest(folder_id: str, path: str, *, framework_risk: bool = False) -> str:
    fields: dict[str, Any] = {"folder_id": folder_id, "path": path, "permission": PERMISSION_WRITE}
    if framework_risk:  # an approval shown without the framework risk cannot be spent once the risk applies
        fields["framework_risk"] = True
    payload = json.dumps(
        fields,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _is_windows_style(text: str) -> bool:
    return os.name == "nt" or bool(_WINDOWS_PREFIX.match(text)) or _WINDOWS_DRIVE_REL.match(text) is not None


def _strip_device_prefix(text: str) -> str:
    r"""``\\?\C:\x`` and ``\\?\UNC\server\share`` name the same folders as ``C:\x`` and ``\\server\share``.

    ``resolve()`` keeps such a prefix, so a framework root written with one would otherwise match no folder.
    """
    match = _DEVICE_PREFIX.match(text)
    if match is None:
        return text
    if match.group("drive"):
        return text[4:]
    return "\\" + text[7:]


def _norm_compare(path: str | Path) -> str:
    text = _strip_device_prefix(str(os.fspath(path)))
    if _is_windows_style(text):
        return ntpath.normcase(ntpath.normpath(text))
    return os.path.normcase(os.path.normpath(text))


def _is_within_path(candidate: str | Path, root: str | Path) -> bool:
    cand_norm = _norm_compare(candidate)
    root_norm = _norm_compare(root)
    cls: type[PurePath] = PureWindowsPath if (_is_windows_style(cand_norm) or _is_windows_style(root_norm)) else PurePath
    try:
        return cls(cand_norm).is_relative_to(cls(root_norm))
    except ValueError:
        return False


def _is_cloud_reparse_tag(tag: int) -> bool:
    return (tag & _REPARSE_TAG_CLOUD_MASK) == _REPARSE_TAG_CLOUD_BASE


def _raw_prefixes(raw: str) -> list[str]:
    """Ordered prefixes from drive/UNC anchor down to ``raw`` without calling ``resolve()``."""
    if _is_windows_style(raw):
        drive, tail = ntpath.splitdrive(raw)
        is_unc = drive.startswith("\\\\")
        anchor = drive if is_unc else (drive + "\\" if not drive.endswith("\\") else drive)
        parts = [seg for seg in re.split(r"[\\/]+", tail) if seg and seg != "."]
        prefixes = [anchor]
        current = anchor
        for part in parts:
            current = ntpath.join(current, part)
            prefixes.append(current)
        return prefixes
    parts = [seg for seg in raw.split("/") if seg and seg != "."]
    prefixes = ["/"]
    current = "/"
    for part in parts:
        current = os.path.join(current, part)
        prefixes.append(current)
    return prefixes


def _validate_syntax(raw: Any) -> str:
    """Validate that ``raw`` is a non-relative, non-traversal absolute folder path."""
    if not isinstance(raw, str):
        raise _invalid_folder("folder_invalid", "Folder path must be a string")
    text = raw.strip()
    if not text or len(text) > 4096 or "\x00" in text:
        raise _invalid_folder("folder_invalid", "Folder path is empty or invalid")
    if text.startswith("\\\\?\\") or text.startswith("\\\\.\\"):
        raise _invalid_folder("folder_invalid", "Device namespace paths are not allowed")
    segments = [seg for seg in re.split(r"[\\/]+", text) if seg]
    if ".." in segments:
        raise _invalid_folder("folder_invalid", "Parent directory references ('..') are not allowed")
    if _WINDOWS_DRIVE_REL.match(text):
        raise _invalid_folder("folder_invalid", "Drive-relative paths are not allowed")
    if text.startswith("\\") and not text.startswith("\\\\"):
        raise _invalid_folder("folder_invalid", "Root-relative paths without a drive are not allowed")
    if text.startswith("\\\\"):
        if not PureWindowsPath(text).is_absolute():
            raise _invalid_folder("folder_invalid", "UNC path must include both server and share")
        return text
    if os.name == "nt":
        drive, tail = ntpath.splitdrive(text)
        if not drive or not tail[:1] in ("\\", "/") or not Path(text).is_absolute():
            raise _invalid_folder("folder_invalid", "Folder path must be an absolute path")
        return text
    if re.match(r"^[A-Za-z]:[\\/]", text):
        if not PureWindowsPath(text).is_absolute():
            raise _invalid_folder("folder_invalid", "Folder path must be an absolute path")
        return text
    if not Path(text).is_absolute():
        raise _invalid_folder("folder_invalid", "Folder path must be an absolute path")
    return text


def _inspect_raw_prefixes(raw: str) -> bool:
    """Check every raw prefix for symlinks or junctions before ``resolve()``; return True if a cloud tag was seen."""
    saw_cloud = False
    for prefix in _raw_prefixes(raw):
        try:
            st = os.lstat(prefix)  # never follows a link or a junction (Windows reports its reparse tag)
        except OSError:
            raise _conflict(
                "folder_unavailable",
                "Project folder or drive is missing or unreachable",
                unavailable_reason="drive_or_folder_missing",
            ) from None
        if stat.S_ISLNK(st.st_mode):
            raise _conflict("folder_link_forbidden", _LINK_MESSAGE)
        tag = int(getattr(st, "st_reparse_tag", 0) or 0)
        if tag in (_REPARSE_TAG_SYMLINK, _REPARSE_TAG_MOUNT_POINT):
            raise _conflict("folder_link_forbidden", _LINK_MESSAGE)
        if tag and _is_cloud_reparse_tag(tag):
            saw_cloud = True
    return saw_cloud


def _framework_checkout() -> Path:
    """Folder holding this copy of the framework: the checkout, or ``site-packages`` for an installed package."""
    return Path(__file__).resolve().parents[2]


class FrameworkOverlap(NamedTuple):
    """How a folder overlaps the framework roots (checkout, worktrees, data folders, bundles, GUI token folder)."""

    inside: bool  # the folder is, or is inside, a framework root
    contains: bool  # a framework root lies strictly inside the folder


def _framework_warnings(overlap: FrameworkOverlap) -> list[dict[str, str]]:
    warnings: list[dict[str, str]] = []
    if overlap.inside:
        warnings.append({
            "code": WARN_FRAMEWORK,
            "message": "This folder is part of the framework or its data "
                       "(its checkout, worktrees, data folders or GUI token folder).",
        })
    if overlap.contains:
        warnings.append({
            "code": WARN_CONTAINS_FRAMEWORK,
            "message": "This folder contains the framework or its data "
                       "(its checkout, worktrees, data folders or GUI token folder).",
        })
    return warnings


def _git_checkout_roots_from(candidate: Path) -> list[Path]:
    """Discover main checkout, common ``.git``, and sibling worktree roots in pure Python (no git subprocess)."""
    roots: list[Path] = []
    base = candidate
    local_worktrees = base / ".local" / "worktrees"
    if local_worktrees.exists():
        roots.append(local_worktrees)
    git_entry = base / ".git"
    commondir: Path | None = None
    if git_entry.is_dir():
        # A main checkout: its ``.git`` folder is the common dir that lists every linked worktree.
        roots.append(git_entry)
        commondir = git_entry
    elif git_entry.is_file():
        try:
            content = git_entry.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return roots
        gitdir_line = next((line for line in content.splitlines() if line.lower().startswith("gitdir:")), None)
        raw_gitdir = gitdir_line.partition(":")[2].strip() if gitdir_line is not None else ""
        if not raw_gitdir:
            return roots
        gitdir = Path(raw_gitdir)
        if not gitdir.is_absolute():
            gitdir = base / gitdir
        roots.append(gitdir)
        try:
            commondir_file = gitdir / "commondir"
            if commondir_file.is_file():
                rel_common = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
                if rel_common:
                    candidate_common = Path(rel_common)
                    commondir = candidate_common if candidate_common.is_absolute() else (gitdir / candidate_common)
        except OSError:
            commondir = None
        if commondir is None and gitdir.parent.name == "worktrees":
            commondir = gitdir.parent.parent

    if commondir is not None:
        try:
            commondir_resolved = commondir.resolve()
        except OSError:
            commondir_resolved = Path(os.path.normpath(str(commondir)))
        roots.append(commondir_resolved)
        if commondir_resolved.name == ".git":
            main_root = commondir_resolved.parent
            roots.append(main_root)
            roots.append(main_root / ".local" / "worktrees")
        worktrees_meta = commondir_resolved / "worktrees"
        try:
            if worktrees_meta.is_dir():
                for item in worktrees_meta.iterdir():
                    meta_gitdir = item / "gitdir"
                    try:
                        if meta_gitdir.is_file():
                            target = meta_gitdir.read_text(encoding="utf-8", errors="replace").strip()
                            if target:
                                wt_path = Path(target)
                                roots.append(wt_path.parent if wt_path.name == ".git" else wt_path)
                    except OSError:
                        continue
        except OSError:
            pass
    return roots


def _folder_display_name(raw_or_path: str | Path) -> str:
    text = str(raw_or_path)
    if _is_windows_style(text):
        name = PureWindowsPath(text).name
        return name if name else text
    name = Path(text).name
    return name if name else text


def _cloud_env_roots() -> list[str]:
    out: list[str] = []
    for var in _CLOUD_ENV_VARS:
        val = os.environ.get(var, "").strip()
        if val:
            out.append(val)
    return out


def _compute_warnings(raw_text: str, resolved: Path, *, saw_cloud_tag: bool) -> list[dict[str, str]]:
    """Compute non-blocking warning items for a valid project folder."""
    warnings: list[dict[str, str]] = []
    raw_norm = _norm_compare(raw_text)
    res_norm = _norm_compare(resolved)

    # 1. wide_folder (6 cases: drive root, UNC root, Path.home(), Desktop/Escritorio, Documents/Documentos, Downloads/Descargas)
    wide = False
    if _is_windows_style(raw_text) or _is_windows_style(str(resolved)):
        drive, tail = ntpath.splitdrive(str(resolved) if _is_windows_style(str(resolved)) else raw_text)
        if drive.startswith("\\\\") and tail.strip("\\/") == "":
            wide = True
        elif drive and not drive.startswith("\\\\") and tail.strip("\\/") == "":
            wide = True
    elif raw_norm == "/" or res_norm == "/":
        wide = True

    if not wide:
        home = Path.home()
        wide_candidates: list[Path] = [home, *(home / name for name in _WIDE_HOME_NAMES)]
        for env_root in _cloud_env_roots():
            base = Path(env_root)
            wide_candidates.extend(base / name for name in _WIDE_HOME_NAMES)
        for candidate in wide_candidates:
            cand_norms = {_norm_compare(candidate)}
            try:
                cand_norms.add(_norm_compare(candidate.resolve()))
            except OSError:
                pass
            if raw_norm in cand_norms or res_norm in cand_norms:
                wide = True
                break

    if wide:
        warnings.append({
            "code": WARN_WIDE,
            "message": "This folder covers a broad area; agents will be able to access everything inside it.",
        })

    # 2. cloud_synced
    cloud = saw_cloud_tag
    if not cloud:
        for candidate_str in (raw_text, str(resolved)):
            cls: type[PurePath] = PureWindowsPath if _is_windows_style(candidate_str) else PurePath
            for part in cls(candidate_str).parts:
                lower = part.casefold()
                if lower in _CLOUD_FOLDER_NAMES or lower.startswith("onedrive -"):
                    cloud = True
                    break
            if cloud:
                break
    if not cloud:
        for env_root in _cloud_env_roots():
            if _is_within_path(raw_text, env_root) or _is_within_path(resolved, env_root):
                cloud = True
                break
    if cloud:
        warnings.append({
            "code": WARN_CLOUD,
            "message": "This folder appears to be synced with cloud storage; heavy agent writes may conflict with sync.",
        })

    # 3. no_git_history (Friction 12)
    try:
        has_git = (resolved / ".git").exists()
    except OSError:
        has_git = False
    if not has_git:
        warnings.append({
            "code": WARN_NO_GIT,
            "message": "This folder has no git history (.git) to undo changes made with write permission.",
        })

    return warnings


def _clean_optional_text(value: Any, *, field: str, max_len: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _invalid_folder(field, f"{field} must be text")
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > max_len or any(ord(ch) < 32 for ch in stripped):
        raise _invalid_folder(field, f"{field} is invalid")
    return stripped


class ProjectFolderServices:
    """``services.project_folders``: local project folder registration, safety validation, and write elevation."""

    def __init__(self, services: ApplicationServices) -> None:
        self._services = services
        self._lock = threading.RLock()
        self._checks: dict[str, tuple[float, int, bool, str | None, list[dict[str, str]]]] = {}
        self._checks_lock = threading.Lock()
        self._checks_generation = 0      # bumped on every invalidation: a check that began before it is not stored

    @property
    def _file(self) -> Path:
        return Path(self._services.settings.local_dir) / FOLDERS_FILE

    def _framework_roots(self) -> list[Path]:
        # Not ``Path.cwd()``: the folder the GUI starts from (e.g. the home folder) is not a framework folder.
        settings = self._services.settings
        checkout = _framework_checkout()
        folders: list[Path] = [checkout]
        folders.extend(_git_checkout_roots_from(checkout))
        token_file = getattr(settings, "gui_token_file", None)
        if token_file:
            folders.append(Path(token_file).parent)
        for attr in (
            "local_dir",
            "data_dir",
            "file_tools_root",
            "executor_workdir_root",
            "runs_dir",
            "assets_dir",
        ):
            value = getattr(settings, attr, None)
            if value:
                folders.append(Path(value))
        data_dir = getattr(settings, "data_dir", None)
        if data_dir:
            folders.append(Path(data_dir) / "installed")
        installed = getattr(self._services, "installed", None)
        installed_root = getattr(installed, "_root", None)
        if installed_root:
            folders.append(Path(installed_root))
        bundles = getattr(self._services, "_bundles", None)
        if isinstance(bundles, Mapping):
            folders.extend(Path(v) for v in bundles.values())
        return folders

    def _framework_forms(self) -> list[str]:
        """Raw and resolved form of each framework root, so neither spelling hides it."""
        forms: list[str] = []
        for root in self._framework_roots():
            forms.append(str(root))
            try:
                forms.append(str(root.resolve()))
            except OSError:
                pass
        return list(dict.fromkeys(forms))

    def _framework_overlap(
        self,
        raw: str,
        resolved: Path | None = None,
        *,
        roots: list[str] | None = None,
    ) -> FrameworkOverlap:
        """Say whether ``raw`` (or its resolved form) is inside a framework root, or holds one inside it."""
        if resolved is None:
            try:
                resolved = Path(raw).resolve()
            except OSError:
                resolved = None
        candidates: list[str | Path] = [raw] if resolved is None else [raw, resolved]
        if roots is None:
            roots = self._framework_forms()
        inside = any(_is_within_path(candidate, root) for candidate in candidates for root in roots)
        contains = any(
            _is_within_path(root, candidate) and not _is_within_path(candidate, root)
            for candidate in candidates
            for root in roots
        )
        return FrameworkOverlap(inside=inside, contains=contains)

    def _validate_path(self, raw: Any, *, roots: list[str] | None = None) -> tuple[str, Path, list[dict[str, str]]]:
        """Check one folder; ``roots`` lets a caller that checks many folders compute the framework roots once.

        Framework folders are never refused: being, being inside or holding one is a warning, and write stays human-only.
        """
        text = _validate_syntax(raw)
        saw_cloud = _inspect_raw_prefixes(text)
        try:
            resolved = Path(text).resolve(strict=True)
        except OSError:
            raise _conflict(
                "folder_unavailable",
                "Project folder or drive is missing or unreachable",
                unavailable_reason="drive_or_folder_missing",
            ) from None
        if not resolved.is_dir():
            raise _invalid_folder("folder_invalid", "Selected path is not a folder")
        overlap = self._framework_overlap(text, resolved, roots=roots)
        warnings = [*_framework_warnings(overlap), *_compute_warnings(text, resolved, saw_cloud_tag=saw_cloud)]
        return str(resolved), resolved, warnings

    def _read_raw(self) -> dict[str, dict[str, Any]]:
        path = self._file
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict) or data.get("schema") != FOLDERS_SCHEMA:
            return {}
        folders = data.get("folders")
        if not isinstance(folders, dict):
            return {}
        out: dict[str, dict[str, Any]] = {}
        for folder_id, entry in folders.items():
            if (
                isinstance(folder_id, str)
                and isinstance(entry, dict)
                and isinstance(entry.get("path"), str)
            ):
                out[folder_id] = dict(entry)
        return out

    def _write_raw(self, entries: Mapping[str, Mapping[str, Any]]) -> None:
        self._invalidate_checks()      # every change to the registry (add, reopen, remove, permission) drops the cached checks
        folder = self._file.parent
        folder.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": FOLDERS_SCHEMA,
            "folders": {key: dict(value) for key, value in entries.items()},
        }
        handle, tmp_name = tempfile.mkstemp(prefix=FOLDERS_FILE + ".", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, indent=2, sort_keys=True, ensure_ascii=False)
                stream.write("\n")
            os.replace(tmp_name, self._file)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def _recent_check(self, raw_path: str) -> tuple[bool, str | None, list[dict[str, str]]] | None:
        """The last check of ``raw_path`` when it is under ``CHECK_TTL_SECONDS`` old and the folder's mtime is unchanged."""
        with self._checks_lock:
            saved = self._checks.get(raw_path)
        if saved is None or _clock() - saved[0] >= CHECK_TTL_SECONDS:
            return None
        try:
            if os.stat(raw_path).st_mtime_ns != saved[1]:
                return None
        except OSError:
            return None
        return saved[2], saved[3], [dict(item) for item in saved[4]]

    def _remember_check(self, raw_path: str, available: bool, reason: str | None, warnings: list[dict[str, str]],
                        generation: int) -> None:
        try:
            mtime = os.stat(raw_path).st_mtime_ns
        except OSError:
            mtime = None
        now = _clock()
        with self._checks_lock:
            if generation != self._checks_generation:
                return                             # the registry changed while this check ran: do not store it
            if mtime is None:
                self._checks.pop(raw_path, None)
                return
            for key in [key for key, saved in self._checks.items() if now - saved[0] >= CHECK_TTL_SECONDS]:
                del self._checks[key]              # expired entries are dropped, so removed paths do not pile up
            self._checks[raw_path] = (now, mtime, available, reason, [dict(item) for item in warnings])

    def _invalidate_checks(self) -> None:
        with self._checks_lock:
            self._checks_generation += 1
            self._checks.clear()

    def _present(self, entry: Mapping[str, Any], *, roots: list[str] | None = None,
                 cached: bool = False, generation: int | None = None) -> dict[str, Any]:
        """Decorate a persisted record with live availability and warnings without mutating storage.

        ``cached`` (the list only) reuses a check under ``CHECK_TTL_SECONDS`` old; choosing and launching never do."""
        raw_path = str(entry["path"])
        if generation is None:
            generation = self._checks_generation
        if cached:
            recent = self._recent_check(raw_path)
            if recent is not None:
                return self._shape(entry, path=raw_path, available=recent[0], unavailable_reason=recent[1],
                                   warnings=recent[2])
        available = True
        unavailable_reason: str | None = None
        warnings: list[dict[str, str]] = []
        try:
            _, _, warnings = self._validate_path(raw_path, roots=roots)
        except ServiceError as exc:
            available = False
            reason = exc.details.get("reason")
            if reason == "folder_unavailable":
                unavailable_reason = exc.details.get("unavailable_reason") or "drive_or_folder_missing"
            else:
                unavailable_reason = str(reason or "folder_unavailable")
        if cached:
            self._remember_check(raw_path, available, unavailable_reason, warnings, generation)
        return self._shape(entry, path=raw_path, available=available, unavailable_reason=unavailable_reason,
                           warnings=warnings)

    @staticmethod
    def _shape(entry: Mapping[str, Any], *, path: str, available: bool, unavailable_reason: str | None,
               warnings: list[dict[str, str]]) -> dict[str, Any]:
        return {
            "id": entry["id"],
            "path": path,
            "name": entry.get("name") or _folder_display_name(path),
            "permission": entry.get("permission") if entry.get("permission") in (PERMISSION_READ, PERMISSION_WRITE) else PERMISSION_READ,
            "office_id": entry.get("office_id"),
            "area_id": entry.get("area_id"),
            "project_name": entry.get("project_name"),
            "mode": entry.get("mode"),
            "created_at": entry.get("created_at"),
            "last_opened_at": entry.get("last_opened_at"),
            "available": available,
            "unavailable_reason": unavailable_reason,
            "warnings": warnings,
        }

    def list(self, *, available_only: bool = False) -> list[dict[str, Any]]:
        """List registered project folders, most recently opened first."""
        generation = self._checks_generation       # before the registry is read: a later change makes these checks stale
        with self._lock:
            entries = self._read_raw()
        roots = self._framework_forms() if entries else []
        items = [self._present(entry, roots=roots, cached=True, generation=generation) for entry in entries.values()]
        if available_only:
            items = [item for item in items if item["available"]]
        items.sort(key=lambda item: (item.get("last_opened_at") or "", item.get("created_at") or "", item["id"]), reverse=True)
        return items

    def get(self, folder_id: str) -> dict[str, Any]:
        """Return one registered folder by id with live status, or 404 ``not_found``."""
        with self._lock:
            entry = self._read_raw().get(folder_id)
        if entry is None:
            raise _not_found(folder_id)
        return self._present(entry)

    def pick(
        self,
        *,
        picker: Callable[..., str | Path | None] | None = None,
        language: str | None = None,
    ) -> dict[str, Any]:
        """Open the native desktop folder dialog and register or bump the chosen folder."""
        titles = {"en": "Select project folder", "es": "Elige la carpeta del proyecto"}
        if language is None:
            title = titles["en"]
        elif language in titles:
            title = titles[language]
        else:
            raise _invalid_folder("language_invalid", "language must be en or es")
        selected = desktop_picker.pick_folder(picker=picker, title=title)
        if selected is None:
            return {"cancelled": True, "folder": None}
        canonical_path, _, _ = self._validate_path(selected)
        norm_new = _norm_compare(canonical_path)
        now = _now()
        with self._lock:
            entries = self._read_raw()
            existing = next(
                (item for item in entries.values() if _norm_compare(item["path"]) == norm_new),
                None,
            )
            if existing is not None:
                existing["last_opened_at"] = now
                entries[existing["id"]] = existing
                self._write_raw(entries)
                return {"cancelled": False, "folder": self._present(existing)}

            folder_id = f"fld-{uuid.uuid4().hex[:12]}"
            while folder_id in entries:
                folder_id = f"fld-{uuid.uuid4().hex[:12]}"
            record: dict[str, Any] = {
                "id": folder_id,
                "path": canonical_path,
                "name": _folder_display_name(canonical_path),
                "permission": PERMISSION_READ,
                "office_id": None,
                "area_id": None,
                "project_name": None,
                "mode": None,
                "created_at": now,
                "last_opened_at": now,
            }
            entries[folder_id] = record
            self._write_raw(entries)
        return {"cancelled": False, "folder": self._present(record)}

    def update_context(
        self,
        folder_id: str,
        *,
        office_id: str | None = None,
        area_id: str | None = None,
        project_name: str | None = None,
        mode: str | None = None,
        touch: bool = False,
        fields_set: set[str] | frozenset[str] | None = None,
    ) -> dict[str, Any]:
        """Update only context metadata and/or ``last_opened_at`` on a registered folder."""
        provided = fields_set if fields_set is not None else {
            name for name, val in (
                ("office_id", office_id),
                ("area_id", area_id),
                ("project_name", project_name),
                ("mode", mode),
            )
            if val is not None
        }
        with self._lock:
            entries = self._read_raw()
            entry = entries.get(folder_id)
            if entry is None:
                raise _not_found(folder_id)
            if "office_id" in provided:
                entry["office_id"] = _clean_optional_text(office_id, field="office_id", max_len=128)
            if "area_id" in provided:
                entry["area_id"] = _clean_optional_text(area_id, field="area_id", max_len=128)
            if "project_name" in provided:
                entry["project_name"] = _clean_optional_text(project_name, field="project_name", max_len=200)
            if "mode" in provided:
                entry["mode"] = _clean_optional_text(mode, field="mode", max_len=64)
            if touch:
                entry["last_opened_at"] = _now()
            entries[folder_id] = entry
            self._write_raw(entries)
        return self._present(entry)

    def request_write_permission(self, folder_id: str) -> dict[str, Any]:
        """Create (or reuse pending) hidden human approval challenge to elevate ``folder_id`` to write."""
        folder = self.resolve_for_launch(folder_id)
        framework_risk = any(item["code"] in _FRAMEWORK_WARNINGS for item in folder["warnings"])
        digest = _write_digest(folder_id, folder["path"], framework_risk=framework_risk)
        destination = f"folder:{folder_id}"
        location = {"source": "project_folder", "folder_id": folder_id, "permission": PERMISSION_WRITE}
        if framework_risk:
            location["risk"] = FRAMEWORK_WRITE_RISK
        approvals = self._services.user_approvals
        with self._lock:
            found = approvals.pending_like(APPROVAL_KIND, sha256=digest, destination=destination)
            if found is None:
                found = approvals.request(
                    kind=APPROVAL_KIND,
                    destination=destination,
                    location=location,
                    sha256=digest,
                )
        warnings = list(folder["warnings"])
        note_lines = [
            f"Granting write permission allows agents to create, modify, and delete files inside {folder['name']}.",
        ]
        if framework_risk:
            note_lines.append(FRAMEWORK_WRITE_RISK)
        for item in warnings:
            note_lines.append(item["message"])
        return {
            "approval_id": found["id"],
            "folder_id": folder_id,
            "permission": PERMISSION_WRITE,
            "sha256": digest,
            "warnings": warnings,
            "note": "\n".join(note_lines),
        }

    def set_permission(
        self,
        folder_id: str,
        permission: str,
        *,
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        """Set folder permission: ``write`` requires a one-use approved challenge; ``read`` needs no approval."""
        if permission not in (PERMISSION_READ, PERMISSION_WRITE):
            raise _invalid_folder("permission_invalid", "permission must be read or write")
        if permission == PERMISSION_READ:
            with self._lock:
                entries = self._read_raw()
                entry = entries.get(folder_id)
                if entry is None:
                    raise _not_found(folder_id)
                entry["permission"] = PERMISSION_READ
                entries[folder_id] = entry
                self._write_raw(entries)
            return self._present(entry)

        folder = self.resolve_for_launch(folder_id)
        approvals = self._services.user_approvals
        destination = f"folder:{folder_id}"
        framework_risk = any(item["code"] in _FRAMEWORK_WARNINGS for item in folder["warnings"])
        digest = _write_digest(folder_id, folder["path"], framework_risk=framework_risk)
        item = approvals.peek(approval_id) if isinstance(approval_id, str) and approval_id else None
        if (
            item is None
            or item.get("kind") != APPROVAL_KIND
            or item.get("state") != "approved"
            or not approvals.consume(approval_id, sha256=digest, destination=destination)
        ):
            raise _conflict(
                "person_required",
                "Granting write permission requires a human approval in the GUI",
                folder_id=folder_id,
            )
        with self._lock:
            entries = self._read_raw()
            entry = entries.get(folder_id)
            if entry is None:
                raise _not_found(folder_id)
            entry["permission"] = PERMISSION_WRITE
            entries[folder_id] = entry
            self._write_raw(entries)
        return self._present(entry)

    def jobs_that_may_write(self, folder_id: str) -> list[dict[str, str]] | None:
        """The running tasks that were created to edit this folder, ``[{"task_id", "title"}]`` (USO-T22).

        The folder's permission is read when an attempt starts, so one already running keeps the permission it started with:
        going back to read only does not reach it, and nothing here stops it. Some of these tasks may be running read only
        already, so this is the most that can still edit. ``None`` when the tasks cannot be read.
        """
        try:
            return [{"task_id": str(task["id"]), "title": str(task["title"])}
                    for task in self._services.tasks.list_tasks(status="running")
                    if task["file_scope"] and (task.get("continuity") or {}).get("folder_id") == folder_id]
        except Exception:
            _logger.warning("The running tasks of a project folder could not be read", exc_info=True)
            return None

    def remove(self, folder_id: str) -> dict[str, Any]:
        """Remove a folder entry from the local list without touching any file on disk."""
        with self._lock:
            entries = self._read_raw()
            if folder_id not in entries:
                raise _not_found(folder_id)
            del entries[folder_id]
            self._write_raw(entries)
        return {"removed": True, "id": folder_id}

    def resolve_for_launch(self, folder_id: str) -> dict[str, Any]:
        """Re-validate a registered folder live before launching an executor or requesting write."""
        with self._lock:
            entry = self._read_raw().get(folder_id)
        if entry is None:
            raise _not_found(folder_id)
        canonical_path, _, warnings = self._validate_path(entry["path"])  # raises when missing, linked or invalid
        return self._shape(entry, path=canonical_path, available=True, unavailable_reason=None, warnings=warnings)
