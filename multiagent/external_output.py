# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Validation and backend persistence for externally produced step output."""
from __future__ import annotations

import json
import hashlib
from pathlib import PurePath
from typing import Any, Sequence

from pydantic import ValidationError

from .backends.base import names_taken
from .contracts import HumanStepSubmission
from .errors import HumanSubmissionError, InvalidStateTransition


EVIDENCE_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".mp4": "video/mp4", ".webm": "video/webm",
    ".wav": "audio/wav", ".ogg": "audio/ogg", ".flac": "audio/flac",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
    ".txt": "text/plain", ".log": "text/plain", ".json": "application/json",
    ".jsonl": "application/x-ndjson",
}


class EvidenceRejected(ValueError):
    pass


def _valid_wav(content: bytes) -> bool:
    if len(content) < 12 or content[:4] != b"RIFF" or content[8:12] != b"WAVE":
        return False
    end = 8 + int.from_bytes(content[4:8], "little")
    if end > len(content) or end < 12:
        return False
    offset = 12
    while offset + 8 <= end:
        size = int.from_bytes(content[offset + 4:offset + 8], "little")
        data = offset + 8
        if data + size > end:
            return False
        if content[offset:offset + 4] == b"fmt ":
            if size < 16:
                return False
            fmt = content[data:data + 16]
            return all(int.from_bytes(fmt[start:start + width], "little")
                       for start, width in ((0, 2), (2, 2), (4, 4), (8, 4), (12, 2), (14, 2)))
        offset = data + size + (size % 2)
    return False


def _valid_ogg(content: bytes) -> bool:
    if len(content) < 28 or content[:4] != b"OggS" or content[4] != 0 or content[5] & 1:
        return False
    segments = content[26]
    if not segments or len(content) < 27 + segments:
        return False
    sizes = content[27:27 + segments]
    packet_size = 0
    for size in sizes:
        packet_size += size
        if size < 255:
            break
    else:
        return False
    body = 27 + segments
    if len(content) < body + sum(sizes):
        return False
    packet = content[body:body + packet_size]
    return ((packet.startswith(b"OpusHead") and len(packet) >= 19)
            or (packet.startswith(b"\x01vorbis") and len(packet) >= 30))


def _valid_flac(content: bytes) -> bool:
    return (len(content) >= 42 and content[:4] == b"fLaC"
            and content[4] & 0x7f == 0
            and int.from_bytes(content[5:8], "big") == 34)


def _valid_mp3(content: bytes) -> bool:
    if len(content) >= 10 and content[:3] == b"ID3":
        size_bytes = content[6:10]
        if (content[3] in (2, 3, 4) and content[4] != 0xff
                and all(byte < 128 for byte in size_bytes)):
            size = sum(byte << shift for byte, shift in zip(size_bytes, (21, 14, 7, 0)))
            return len(content) >= 10 + size
    if len(content) < 4:
        return False
    header = int.from_bytes(content[:4], "big")
    return (header >> 21 == 0x7ff
            and (header >> 19) & 3 != 1
            and (header >> 17) & 3 != 0
            and (header >> 12) & 15 != 15
            and (header >> 10) & 3 != 3)


def _valid_m4a(content: bytes) -> bool:
    if len(content) < 16 or content[4:8] != b"ftyp":
        return False
    size = int.from_bytes(content[:4], "big")
    if size < 16 or size > len(content) or (size - 16) % 4:
        return False
    brands = (content[8:12],) + tuple(content[offset:offset + 4]
                                      for offset in range(16, size, 4))
    return any(brand in (b"M4A ", b"M4B ") for brand in brands)


def check_evidence(name: str, content: bytes, *, file_limit: int) -> str:
    if (not name or name in {".", ".."} or "/" in name or "\\" in name or ":" in name
            or PurePath(name).name != name or any(ord(c) < 32 for c in name)):
        raise EvidenceRejected("Evidence filename must contain no path")
    kind = EVIDENCE_TYPES.get(PurePath(name).suffix.lower())
    if kind is None:
        raise EvidenceRejected("Evidence type is not allowed")
    if len(content) > file_limit:
        raise EvidenceRejected("Evidence file exceeds the size limit")
    valid = {
        "image/png": lambda: content.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": lambda: content.startswith(b"\xff\xd8\xff"),
        "image/webp": lambda: content.startswith(b"RIFF") and content[8:12] == b"WEBP",
        "video/mp4": lambda: content[4:8] == b"ftyp",
        "video/webm": lambda: content.startswith(b"\x1a\x45\xdf\xa3"),
        "audio/wav": lambda: _valid_wav(content),
        "audio/ogg": lambda: _valid_ogg(content),
        "audio/flac": lambda: _valid_flac(content),
        "audio/mpeg": lambda: _valid_mp3(content),
        "audio/mp4": lambda: _valid_m4a(content),
    }
    if kind in valid:
        if not valid[kind]():
            raise EvidenceRejected("Evidence signature does not match its extension")
    else:
        try:
            decoded = content.decode("utf-8")
            if "\x00" in decoded:
                raise ValueError("NUL byte")
            if kind == "application/json":
                json.loads(decoded)
            elif kind == "application/x-ndjson":
                for line in decoded.splitlines():
                    if line.strip():
                        json.loads(line)
        except (UnicodeError, ValueError) as exc:
            raise EvidenceRejected("Evidence is not valid UTF-8 text or JSON") from exc
    return kind


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def external_step(backend, run_id: str):
    run = backend.store.get_run(run_id)
    if run["status"] != "waiting_human" or run.get("cancel_requested"):
        raise InvalidStateTransition("The run is not waiting for external output")
    reason = run.get("waiting_reason")
    if reason in {"execute_step", "research"}:
        try:
            run, pending, index, step, schema = backend._human_step_context(run_id)
        except HumanSubmissionError as exc:
            raise InvalidStateTransition(str(exc)) from exc
        return run, pending, index, step, schema
    if reason != "review":
        raise InvalidStateTransition("The run is not waiting for external output")
    definition = backend.preflight(run["workflow_id"])
    index = int(run["current_step"])
    if index >= len(definition.steps):
        raise InvalidStateTransition("The review step is missing")
    step = definition.steps[index]
    attempt = run.get("waiting_attempt")
    if (step.id != run.get("waiting_step") or type(attempt) is not int or attempt < 1
            or backend.store.latest_step_attempt(run_id, step.id) != attempt):
        raise InvalidStateTransition("The review attempt has changed")
    old = next((item for item in backend.store.list_step_attempts(run_id, step.id)
                if item["attempt"] == attempt and item["status"] == "completed"), None)
    if old is None:
        raise InvalidStateTransition("The review attempt is missing")
    backend.store.review_artifact(run_id, step_id=step.id, attempt=attempt)
    return run, old, index, step, backend.output_schemas[step.contract]


def external_output(backend, run_id: str, output: dict[str, Any], *, commit: bool = False,
                    waiting: Sequence[Any] | None = None):
    """Validate an external result; with ``commit``, store it on the wait the run has now.

    ``waiting`` is the wait the caller checked (status, reason, step and attempt): when the run already waits for
    something else, the result is refused instead of falling on it (ORQ-T83).
    """
    run, source, index, step, schema = external_step(backend, run_id)
    if waiting is not None and list(waiting) != [
            run["status"], run["waiting_reason"], run["waiting_step"], run["waiting_attempt"]]:
        raise InvalidStateTransition("The run is waiting for something else; read the run again")
    try:
        raw = json.dumps(output, ensure_ascii=False)
        if getattr(backend, "name", "native") == "native":
            parsed = backend._validate_human_response(run, step, schema, raw)
        else:
            parsed = backend._validate_human_response(schema, raw)
    except (HumanSubmissionError, ValidationError, ValueError, TypeError) as exc:
        raise HumanSubmissionError(f"External output does not satisfy {step.contract}: {exc}") from exc
    data = parsed.model_dump(mode="json")
    if not commit:
        return data
    if run["waiting_reason"] in {"execute_step", "research"}:
        return backend.submit_human_step(
            run_id, HumanStepSubmission(raw_response=raw, provider="external_output", model="external"),
            **names_taken(backend.submit_human_step, step_id=run["waiting_step"], attempt=run["waiting_attempt"]))

    def write_file(attempt: int) -> str:
        path = backend.artifacts.write(run_id=run_id, step_index=index, step_id=step.id, attempt=attempt, data=data,
                                       replace=True)
        return backend.artifacts.shown(path)

    backend.store.save_external_review(run, source, normalized=data, kind=step.contract, write_file=write_file)
    return backend.store.get_run(run_id)
