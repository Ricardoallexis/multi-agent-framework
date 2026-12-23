# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""One-use review of secrets before a non-local model receives text."""
from __future__ import annotations

import hashlib
import re
import secrets
from collections import Counter
from typing import Any, Callable, Mapping

from .call_guards import ORDER_SECRET, PROCEED, CallContext, Pause, RunState, Stop, Verdict
from .contracts import WaitingReason
from .egress_guard import _PATTERNS, findings

SECRET_TYPES = frozenset({"private_key", "secret_key", "bearer", "long_token"})
EVENT_APPROVED = "secret_approved"
EVENT_RELEASED = "secret_released"

_SECRET_PATTERNS = tuple((kind, pattern) for kind, pattern in _PATTERNS if kind in SECRET_TYPES)
# A JSON escape, with any number of backslashes: JSON inside JSON escapes them again.
_ESCAPE = re.compile(r"""(?<!\\)\\+(?:[nrtbf"/]|u([0-9a-fA-F]{4}))""")
_LONG_WORD = re.compile(r"\S{32,}")                 # a long token is at least this long


def _blank(escape: re.Match[str]) -> str:
    """The escape as spaces of the same length.

    One that stands for a letter or a digit is part of a word and stays. A quote keeps its mark after the spaces:
    without it a quoted name such as ``"password": None`` in pasted code would read as an assignment.
    """
    code = escape.group(1)
    if code is not None and (chr(int(code, 16)).isalnum() or int(code, 16) == ord("_")):
        return escape.group()
    mark = '"' if escape.group().endswith('"') else " "
    return mark.rjust(len(escape.group()))


def _secrets_after_escapes(text: str, view: str) -> list[tuple[int, int, str]]:
    """The secret spans of ``view``, which is ``text`` with its JSON escapes as spaces."""
    found = [(m.start(), m.end(), kind) for kind, pattern in _SECRET_PATTERNS for m in pattern.finditer(view)]
    # What makes a long token harmless (a URL, a UUID, a digest) is in its own word, so only a word that an escape
    # touches can read differently here than in ``text``.
    for word in _LONG_WORD.finditer(view):
        start, end = word.span()
        if view[start - 1:start] != text[start - 1:start] or view[end:end + 1] != text[end:end + 1]:
            found.extend((start + first, start + last, kind)
                         for first, last, kind in findings(word.group(), include_entropy=True) if kind == "long_token")
    return found


def _from_escape(text: str, start: int) -> int:
    """``start``, or where the escape that holds it begins."""
    first = start
    while first and text[first - 1] == "\\":
        first -= 1
    escape = _ESCAPE.match(text, first)
    return first if escape and escape.end() > start else start


def scan_text(text: str) -> list[tuple[int, int, str]]:
    """Return secret spans in outbound text; personal data stays with egress.

    Text that travels as JSON writes a line break as a backslash and an ``n``, and that letter hides the start of a key
    from the patterns. The text is therefore read as it is and again with its JSON escapes as spaces. The second
    reading only adds: whatever the first one finds stays found. The spans are always those of ``text``, and one that
    starts in the middle of an escape takes the whole escape, so replacing it leaves the JSON around it readable.
    """
    found = [match for match in findings(text, include_entropy=True) if match[2] in SECRET_TYPES]
    if "\\" not in text:
        return found
    view = _ESCAPE.sub(_blank, text)
    if view != text:
        found.extend(_secrets_after_escapes(text, view))
    merged: list[tuple[int, int, str]] = []
    for start, end, kind in sorted(((_from_escape(text, start), end, kind) for start, end, kind in found),
                                   key=lambda item: (item[0], -item[1])):
        if merged and start < merged[-1][1]:
            first, last, known = merged[-1]
            merged[-1] = (first, max(last, end), kind if known == "long_token" else known)
        else:
            merged.append((start, end, kind))
    return merged


def masked_sample(text: str, matches: list[tuple[int, int, str]]) -> str:
    """Show the finding kind and a few edge characters, never a complete value."""
    samples = []
    for start, end, kind in matches[:3]:
        value = text[start:end]
        samples.append(f"{kind}: {value[:3]}…{value[-3:]}" if len(value) > 8 else f"{kind}: ***")
    return "; ".join(samples)[:160]


def destination(call: CallContext) -> dict[str, str]:
    return {"model_id": call.model_id, "tier": str(getattr(call.spec, "tier", ""))}


def identity(call: CallContext, digest: str) -> dict[str, Any]:
    return {"step_id": call.step_id, "attempt": call.attempt, "model_id": call.model_id,
            "ordinal": call.ordinal, "retry": call.retry, "sha256": digest}


class SecretGuard:
    name = "secret"
    order = ORDER_SECRET
    observer = False
    skippable = False

    def __init__(self, *, egress: Mapping[str, Any] | None = None,
                 emit: Callable[[str, dict[str, Any]], None] | None = None,
                 approvals: Any = None, approval_id: str | None = None):
        self.egress = egress or {}
        self.emit = emit
        self.approvals = approvals
        self.approval_id = approval_id

    def check(self, call: CallContext, state: RunState) -> Verdict:
        if str(getattr(call.spec, "tier", "")).casefold() == "local":
            return PROCEED
        if call.outgoing_text is None:
            return Stop("secret_review_required", "Outbound text is unavailable for secret screening")
        matches = scan_text(call.outgoing_text)
        if not matches:
            return PROCEED
        action = self.egress.get("action", "off")
        if action in ("block", "redact"):
            # The egress guard reads the text only as it is: what only the reading without escapes finds stays here.
            seen = [(_from_escape(call.outgoing_text, start), end)
                    for start, end, _ in findings(call.outgoing_text, include_entropy=True)]
            missed = [match for match in matches
                      if not any(start <= match[0] and match[1] <= end for start, end in seen)]
        if action == "block":
            if missed and not seen:
                counts = dict(Counter(kind for _, _, kind in missed))
                return Stop("egress_blocked", "Outbound content was blocked by the egress policy",
                            details={"findings": counts})
            return PROCEED  # the egress guard blocks this same text
        if action == "redact":
            if call.replace_outgoing is None:
                return Stop("secret_review_required", "Outbound text cannot be redacted")
            if not missed:
                return PROCEED  # egress redacts all kinds, including entropy, in the chain

        digest = hashlib.sha256(call.outgoing_text.encode("utf-8")).hexdigest()
        wanted = identity(call, digest)
        target = destination(call)
        if self.approval_id and self.approvals is not None and self.approvals.consume(
                self.approval_id, sha256=digest, destination=target):
            return PROCEED

        released = {event.get("payload", {}).get("approval_id") for event in state.get("events") or ()
                    if event.get("event_type") == EVENT_RELEASED}
        for event in state.get("events") or ():
            payload = event.get("payload") or {}
            if (event.get("event_type") == EVENT_APPROVED and payload.get("approval_id") not in released
                    and all(payload.get(key) == value for key, value in wanted.items())
                    and payload.get("destination") == target):
                if self.emit is None:
                    return Stop("secret_review_required", "Cannot record secret approval use")
                self.emit(EVENT_RELEASED, {**wanted, "approval_id": payload["approval_id"], "destination": target})
                return PROCEED

        approval_id = secrets.token_urlsafe(24)
        request = {**wanted, "approval_id": approval_id, "destination": target,
                   "secret_types": sorted({kind for _, _, kind in matches}),
                   "masked_sample": masked_sample(call.outgoing_text, matches)}
        if self.approvals is not None:
            created = self.approvals.request(kind="secret_send", destination=target,
                                             location={"source": "model"},
                                             secret_types=request["secret_types"],
                                             masked_sample=request["masked_sample"], sha256=digest)
            request["approval_id"] = created["id"]
        return Pause(WaitingReason.SECRET_REVIEW.value, request, "Secret review required")
