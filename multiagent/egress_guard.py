"""Deterministic outbound screening. Events contain only finding kinds and counts.

Patterns deliberately favor recall for block and escalate; formatted personal data can
produce false positives. Redaction never persists the source or a reversal map.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from typing import Any, Callable, Collection, Iterator, Mapping

from .call_guards import ORDER_EGRESS, PROCEED, CallContext, Pause, RunState, Stop, Verdict
from .contracts import EgressBlocked, WaitingReason

GUARD_NAME = "egress"
SCHEMA = "multiagent.egress/1"
EVENT_APPROVED = "egress_approved"
EVENT_RELEASED = "egress_released"
EVENT_REJECTED = "egress_rejected"
SECRET_TYPES = frozenset({"private_key", "secret_key", "bearer", "long_token"})      # the other kinds are personal data


class _Emails:
    """The email pattern, in time that grows with the text and not with its square.

    Written as ``\\b[...]+@...`` alone, every dot, hyphen or percent sign of a long word with no ``@`` starts a new try
    over the rest of that word: a 40 KB encoded link took seconds. Here a word that is not an email is taken whole and
    dropped. The same emails are found: all the tries of one word end at the same place, so if the first fails all do.
    """
    _WORD = re.compile(r"\b[A-Z0-9._%+-]++(@[A-Z0-9.-]+\.[A-Z]{2,}\b)?", re.I)

    def finditer(self, text: str) -> Iterator[re.Match[str]]:
        return (m for m in self._WORD.finditer(text) if m.group(1)) if "@" in text else iter(())


def _has_mixed_case_digits(value: str) -> bool:
    return any(char.isupper() for char in value) and any(char.islower() for char in value) and any(char.isdigit() for char in value)


def _has_letters_and_digits(value: str) -> bool:
    return any(char.isalpha() for char in value) and any(char.isdigit() for char in value)


class _LabeledSecrets:
    """A password, a PIN or a key named in plain words, in Spanish or in English.

    Narrow on purpose: a step of an office cannot be approved, so a false stop blocks it. ``clave`` and ``token`` are
    ordinary words too, and only a value with capitals, small letters and digits counts after them. After ``es`` or ``is``
    a password needs letters and digits, because "la contraseña es obligatoria" is not one. A blank that waits to be
    filled in (``[tu contraseña]``, ``________``) is not a secret; a value inside the brackets is.

    It reads the text without its JSON escapes, which would join the last word of a line to the first of the next.
    """
    _OF = (r"(?:[ \t]++(?:de(?:[ \t]++(?:la|las|los|mi|tu|su))?+|del|para|for(?:[ \t]++(?:the|my|your))?+|of(?:[ \t]++the)?+)"
           r"[ \t]++[\w\\\u0300-\u036f-]++)?+")                       # "del wifi", "de API", "for the router"
    _END = r"(?:\*{1,2}(?!\*)|<(?:/\w{1,10}|br ?/?)>)*+"             # the end of a bold label, or of its tag
    _IS = (rf"{_END}(?:(?:\s++(?:es|is){_END})?+\s*+[:=]{_END}(?:\s*+\|)?+\s*+"      # the bar: the next cell of a table
           r"|\s++(?P<word>es|is)\s++)")
    _VALUE = r"(?P<value>[^\s,;]++)"
    # The tilde may be a mark of its own; JSON writes it as an escape too, which is spaces here, and the whole letter as another.
    _PASSWORD = re.compile(rf"\b(?:contrase(?:ñ|n(?:\u0303| {{6,12}})?+|\\++u00[fd]1)a|password|passwd){_OF}{_IS}{_VALUE}", re.I)
    _KEY = re.compile(rf"\b(?:clave|pwd|token|api[ \t-]+key|api_key|client_secret|access_token|aws_secret_access_key)"
                      rf"{_OF}{_IS}{_VALUE}", re.I)
    _PIN = re.compile(rf"\bpin{_OF}{_IS}(?P<value>[\"'`*(\[<«“]*+\d{{4,}}+(?!\w|[./-]\w))", re.I)
    _BLANK = re.compile(r"[*_`\"'«“(]*+(?:\[(?P<square>[^\[\]\r\n]{0,120}+)\]|<(?!/)(?P<angle>[^<>\r\n]{1,120}+)>)?+"
                        r"[-_*.…•–—`\"'»”)\]}|]*+(?=[\s,;:!?]|\Z)")
    _BULLET = re.compile(r"[-*•–—]{1,2}\s++([^\s,;]++)")
    # The word that follows a blank in its line. A line break is two spaces or more in the text without its escapes.
    _AFTER = re.compile(r"(?:[ \t]?[:=,;|])?[ \t]?([^\s,;]++)")
    _COVERED = re.compile(r"REDACTED:\w+:\d+")
    _WORD = re.compile(r"[\"'`*(\[<«“]*+([^<>|&\"'`«»“”]*+)")          # the value without quotes, tags or the next cell
    _LETTER = re.compile(r"\\+u([0-9a-f]{4})", re.I)

    def _letters(self, value: str) -> str:
        """``value`` with the letters that JSON wrote as escapes: the digits of an escape are not digits of the value."""
        return self._LETTER.sub(lambda escape: chr(int(escape[1], 16)), value) if "\\" in value else value

    def _plain(self, value: str) -> str:
        return self._letters(self._WORD.match(value).group(1))

    def _judged(self, text: str, match: re.Match[str]) -> tuple[str | None, int]:
        """The word that says whether the value is a secret, ``None`` for a blank, and where the value ends."""
        blank = self._BLANK.match(text, match.start("value"))
        if blank is None:
            return self._plain(match["value"]), match.end()
        if bullet := self._BULLET.match(text, match.start("value")):        # the next item of a list, or the value in one
            word = self._plain(bullet[1])
            return (word if _has_letters_and_digits(word) else None), bullet.end()
        inside = self._letters(blank["square"] or blank["angle"] or "")
        if self._COVERED.fullmatch(inside):                  # the value is covered already: the next word is not its value
            return None, max(match.end(), blank.end())
        words = inside.split()
        real = [word for word in words if _has_mixed_case_digits(word) or (len(words) == 1 and _has_letters_and_digits(word))]
        if not real and (after := self._AFTER.match(text, blank.end())) and _has_mixed_case_digits(word := self._plain(after[1])):
            return word, after.end()
        return (real[0] if real else None), max(match.end(), blank.end())

    def _named(self, pattern: re.Pattern[str], text: str, accepts: Callable[[str, bool], bool]) -> Iterator[tuple[int, int]]:
        start = 0
        while match := pattern.search(text, start):
            word, end = self._judged(text, match)
            if word is not None and accepts(word, match["word"] is not None):
                yield match.start(), end
            # Another label may begin inside a value, as in "la clave es contraseña: ...": a short one is read again.
            start = match.start("value") if len(match["value"]) <= 64 else match.end()

    def spans(self, text: str) -> Iterator[tuple[int, int]]:
        yield from self._named(self._PASSWORD, text, lambda word, prose: not prose or _has_letters_and_digits(word))
        yield from self._named(self._KEY, text, lambda word, prose: _has_mixed_case_digits(word))
        # The digits alone: the masked sample of an approval shows three characters of each end, too many of a PIN.
        yield from (match.span("value") for match in self._PIN.finditer(text))


_LABELED = _LabeledSecrets()
# An assignment stops whatever its value is, except a blank that waits to be filled in.
_ASSIGNMENT = re.compile(r"\b(?:aws_secret_access_key|password|passwd|api_key|client_secret|access_token)"
                         r"\s*[:=]\s*(?P<value>[^\s,;]+)", re.I)
_PATTERNS = (
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----[\s\S]*?(?:-----END (?:[A-Z]+ )*PRIVATE KEY-----|\Z)", re.I)),
    ("secret_key", re.compile(r"\b(?:sk-[A-Za-z0-9_-]{24,}|sk_live_[A-Za-z0-9]{16,}|AIza[A-Za-z0-9_-]{20,}|(?:AKIA|ASIA)[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{20,})\b")),
    ("secret_key", _ASSIGNMENT),
    ("bearer", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{20,}={0,2}\b", re.I)),
    ("bearer", re.compile(r"\bAuthorization\s*:\s*Basic\s+[A-Za-z0-9+/]{12,}={0,2}\b", re.I)),
    ("bearer", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("email", _Emails()),
    ("financial", re.compile(r"\b(?:[A-Z]{2}\d{2}[A-Z0-9]{11,30}|(?:\d[ -]?){15,18}\d)\b", re.I)),
    ("phone", re.compile(r"(?<!\w)(?<![0-9a-fA-F]{4}-)(?:\+\d{1,3}[ .-]?)?(?:\(\d{2,4}\)|\d{2,4})[ .-]?\d{3,4}[ .-]?\d{4}(?!\w)")),
    ("phone", re.compile(r"(?<!\w)(?<![0-9a-fA-F]{4}-)(?:\+\d{1,3}[ .-]?)?\d{3}[ .-]?\d{3}[ .-]?\d{3}(?!\w)")),
    ("document", re.compile(r"\b(?:[A-Z]{4}\d{6}[HM][A-Z]{5}[A-Z0-9]{2}|[A-Z&Ñ]{3,4}\d{6}[A-Z0-9]{3}|\d{3}-\d{2}-\d{4}|\d{8}[A-Z])\b", re.I)),
)
_LONG_TOKEN = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z0-9+/=_-]{32,}(?![A-Za-z0-9_])")
_PATH_WORD = re.compile(r"(?:[a-z]{1,16}|[A-Z][a-z]{0,15}|[A-Z]{1,10}|[0-9]{1,4})\Z")
_HEX = re.compile(r"[0-9a-fA-F]+\Z")
_HEX_RUN = re.compile(r"(?<![A-Za-z0-9])[0-9a-fA-F]{32,}(?![A-Za-z0-9])")
_UUID = re.compile(r"(?<![0-9a-fA-F-])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![0-9a-fA-F-])")
_BLOB_REF = re.compile(r"blob:sha256:[0-9a-fA-F]{64}\b")
_DIGEST_REF = re.compile(r"\bsha256=[0-9a-fA-F]{64}\b")
_URL_PATH = re.compile(r"https?://[^/\s]+(/[^\s?#]*)", re.I)
_URL_SEGMENT = re.compile(r"[A-Za-z0-9+=_-]{32,}\Z")
# A JSON escape, with any number of backslashes: JSON inside JSON escapes them again.
_ESCAPE = re.compile(r"""(?<!\\)\\+(?:[nrtbf"/]|u([0-9a-fA-F]{4}))""")
_LONG_WORD = re.compile(r"\S{32,}")                 # a long token is at least this long
_NUMBERS = frozenset({"financial", "phone", "document"})      # each has a digit among its first five characters
_DIGIT = re.compile(r"\d")


def _looks_file_path(value: str) -> bool:
    """Slash-separated words and short numbers. Not a mix of cases and digits, nor two long groups of capitals: a recovery code."""
    if "/" not in value[1:-1] or _has_mixed_case_digits(value):
        return False
    parts = re.split(r"[/_-]", value)
    return all(_PATH_WORD.fullmatch(part) for part in parts) and sum(len(part) > 3 and part.isupper() for part in parts) < 2


def _looks_secret_token(value: str, *, escaped_path_prefix: bool = False) -> bool:
    if _HEX.fullmatch(value) or _UUID.fullmatch(value):
        return False
    if _has_mixed_case_digits(value):
        return True
    # A JSON line break leaves its final letter next to the path in the raw view.
    if _looks_file_path(value) or (escaped_path_prefix and _looks_file_path(value[1:])):
        return False
    counts = Counter(value)
    entropy = -sum((count / len(value)) * math.log2(count / len(value)) for count in counts.values())
    return entropy >= 4.0


def findings(text: str, *, include_entropy: bool = False) -> list[tuple[int, int, str]]:
    """One reading of ``text`` exactly as it is. Text that may travel as JSON needs ``outbound_findings``."""
    return _with_labeled(_by_shape(text, include_entropy), without_escapes(text))


def _with_labeled(found: list[tuple[int, int, str]], view: str) -> list[tuple[int, int, str]]:
    """``found`` and the secrets that only the word before them gives away. A secret found by its shape keeps its kind."""
    merged: list[tuple[int, int, str]] = []
    for start, end, kind in sorted([*found, *((start, end, "") for start, end in _LABELED.spans(view))],
                                   key=lambda item: (item[0], -item[1])):
        if merged and start < merged[-1][1]:
            first, last, known = merged[-1]
            merged[-1] = (first, max(last, end), known if known in SECRET_TYPES or (kind and kind not in SECRET_TYPES) else kind)
        else:
            merged.append((start, end, kind))
    return [(start, end, kind or "secret_key") for start, end, kind in merged]


def _by_shape(text: str, include_entropy: bool) -> list[tuple[int, int, str]]:
    assignment_view = without_escapes(text)
    matches = [(m.start(), m.end(), kind) for kind, pattern in _PATTERNS for m in pattern.finditer(text)
               if pattern is not _ASSIGNMENT or _LABELED._judged(assignment_view, m)[0] is not None]
    if include_entropy:
        uuid_spans = [m.span() for m in _UUID.finditer(text)]
        uuid_spans.extend(m.span() for m in _HEX_RUN.finditer(text))
        excluded = [m.span() for m in _BLOB_REF.finditer(text)]
        excluded.extend(m.span() for m in _DIGEST_REF.finditer(text))
        excluded.extend(uuid_spans)
        url_paths = [m.span(1) for m in _URL_PATH.finditer(text)]
        excluded.extend(url_paths)
        matches.extend((m.start(), m.end(), "long_token") for m in _LONG_TOKEN.finditer(text)
                       if _looks_secret_token(m.group(), escaped_path_prefix=
                                              text[m.start() - 1:m.start() + 1] in (r"\n", r"\r", r"\t", r"\b", r"\f"))
                       and not any(start <= m.start() and m.end() <= end for start, end in excluded)
                       and not any(m.start() < end and start < m.end() for start, end in url_paths))
        for start, end in url_paths:
            path = text[start:end]
            for segment in re.finditer(r"[^/]+", path):
                value = segment.group()
                if _URL_SEGMENT.fullmatch(value) and _has_mixed_case_digits(value):
                    matches.append((start + segment.start(), start + segment.end(), "long_token"))
    matches.sort(key=lambda item: (item[0], -item[1]))
    accepted: list[tuple[int, int, str]] = []
    for start, end, kind in matches:
        if accepted and start < accepted[-1][1]:
            previous_start, previous_end, previous_kind = accepted[-1]
            # A key in the user part of an address (``https://user:<key>@host``) also reads as an email: it is a secret.
            hidden = previous_kind not in SECRET_TYPES and kind in SECRET_TYPES
            accepted[-1] = (previous_start, max(previous_end, end), kind if hidden else previous_kind)
            continue
        accepted.append((start, end, kind))
    return accepted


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


def without_escapes(text: str) -> str:
    """``text`` with its JSON escapes as spaces: same length, so a span of one is a span of the other."""
    return _ESCAPE.sub(_blank, text) if "\\" in text else text


def whole_escape(text: str, start: int) -> int:
    """``start``, or where the escape that holds it begins."""
    first = start
    while first and text[first - 1] == "\\":
        first -= 1
    escape = _ESCAPE.match(text, first)
    return first if escape and escape.end() > start else start


def _long_tokens_after_escapes(text: str, view: str) -> list[tuple[int, int, str]]:
    # What makes a long token harmless (a URL, a UUID, a digest) is in its own word, so only a word that an escape
    # touches can read differently in ``view`` than in ``text``.
    found = []
    for word in _LONG_WORD.finditer(view):
        start, end = word.span()
        if view[start - 1:start] != text[start - 1:start] or view[end:end + 1] != text[end:end + 1]:
            found.extend((start + first, start + last, kind)
                         for first, last, kind in _by_shape(word.group(), True) if kind == "long_token")
    return found


def _numbers_after_escapes(text: str, view: str, kinds: Collection[str]) -> list[tuple[int, int, str]]:
    # None of these holds two spaces or a quote, so none crosses an escape, and only one at the start of a stretch
    # between two escapes can read differently in ``view`` than in ``text``: the stretches without a digit there are
    # skipped. Same result as reading all of ``view``, in a fraction of the time.
    patterns = [(kind, pattern) for kind, pattern in _PATTERNS if kind in kinds]
    escapes = [m.span() for m in _ESCAPE.finditer(text) if view[m.start()] != "\\"]
    ends = [start for start, _ in escapes[1:]] + [len(text)]
    return [(m.start(), m.end(), kind) for (_, start), end in zip(escapes, ends)
            if _DIGIT.search(view, start, min(start + 5, end))
            for kind, pattern in patterns for m in pattern.finditer(view, start, end)]


def outbound_findings(text: str, *, include_entropy: bool = False,
                      kinds: Collection[str] | None = None) -> list[tuple[int, int, str]]:
    """``findings`` for text that travels as JSON, in whole or in part; ``kinds`` keeps only those kinds.

    JSON writes a line break as a backslash and an ``n``, and that letter hides the start of a key, a phone or a
    document from the patterns. The text is therefore read as it is and again with its JSON escapes as spaces. The
    second reading only adds: whatever the first one finds stays found. The spans are always those of ``text``, and one
    that starts in the middle of an escape takes the whole escape, so replacing it leaves the JSON around it readable.
    """
    found = [match for match in _by_shape(text, include_entropy) if kinds is None or match[2] in kinds]
    view = without_escapes(text)
    if view != text:
        wanted = {kind for kind, _ in _PATTERNS if kinds is None or kind in kinds}
        found.extend((m.start(), m.end(), kind) for kind, pattern in _PATTERNS if kind in wanted - _NUMBERS
                     for m in pattern.finditer(view)
                     if pattern is not _ASSIGNMENT or _LABELED._judged(view, m)[0] is not None)
        if wanted & _NUMBERS:
            found.extend(_numbers_after_escapes(text, view, wanted & _NUMBERS))
        if include_entropy and (kinds is None or "long_token" in kinds):
            found.extend(_long_tokens_after_escapes(text, view))
    merged: list[tuple[int, int, str]] = []
    for start, end, kind in sorted(((whole_escape(text, start), end, kind) for start, end, kind in found),
                                   key=lambda item: (item[0], -item[1])):
        if merged and start < merged[-1][1]:
            first, last, known = merged[-1]
            # The more exact name of the same secret, or a secret that also reads as personal data.
            named = kind in SECRET_TYPES and (known == "long_token" or known not in SECRET_TYPES)
            merged[-1] = (first, max(last, end), kind if named else known)
        else:
            merged.append((start, end, kind))
    return _with_labeled(merged, view) if kinds is None or "secret_key" in kinds else merged


def redact(text: str, matches: list[tuple[int, int, str]]) -> str:
    parts: list[str] = []
    counters: Counter[str] = Counter()
    cursor = 0
    merged: list[tuple[int, int, str]] = []
    for start, end, kind in sorted(matches):
        if merged and start < merged[-1][1]:
            prior_start, prior_end, prior_kind = merged[-1]
            merged[-1] = (prior_start, max(prior_end, end), prior_kind)
        else:
            merged.append((start, end, kind))
    for start, end, kind in merged:
        counters[kind] += 1
        parts.extend((text[cursor:start], f"[REDACTED:{kind}:{counters[kind]}]"))
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def _identity(call: CallContext, digest: str) -> dict[str, Any]:
    return {"step_id": call.step_id, "attempt": call.attempt, "model_id": call.model_id,
            "ordinal": call.ordinal, "retry": call.retry, "text_sha256": digest}


def is_egress_pause(payload: Mapping[str, Any]) -> bool:
    return payload.get("guard") == GUARD_NAME and payload.get("waiting_reason") == WaitingReason.EGRESS_REVIEW.value


def approval_from_pause(paused: Mapping[str, Any], *, approval_id: str, by: str, channel: str) -> dict[str, Any]:
    request = paused.get("request") if isinstance(paused.get("request"), Mapping) else {}
    return {"schema": SCHEMA, "approval_id": approval_id, "step_id": paused.get("step_id"),
            "attempt": paused.get("attempt"), "model_id": paused.get("model_id"),
            "ordinal": request.get("ordinal"), "retry": request.get("retry"),
            "text_sha256": request.get("text_sha256"), "findings": request.get("findings"),
            "by": by, "channel": channel}


class EgressGuard:
    name = GUARD_NAME
    order = ORDER_EGRESS
    observer = False

    def __init__(self, policy: Mapping[str, Any], *, emit: Callable[[str, dict[str, Any]], None] | None = None,
                 secret_guarded: bool = False):
        if policy.get("action") not in ("redact", "block", "escalate"):
            raise ValueError("Unknown egress action")
        self.policy = policy
        self.emit = emit
        self.secret_guarded = secret_guarded

    def check(self, call: CallContext, state: RunState) -> Verdict:
        if call.outgoing_text is None:
            if self.policy["action"] in ("block", "escalate"):
                return Stop("egress_blocked", "Outbound text is unavailable for screening")
            return PROCEED
        if getattr(call.spec, "tier", "").casefold() == "local" and not self.policy.get("include_local", False):
            return PROCEED
        action = self.policy["action"]
        if action not in ("redact", "block", "escalate"):
            return Stop("egress_blocked", "Unknown egress action")
        kinds = None
        if action == "escalate" and self.secret_guarded and getattr(call.spec, "tier", "").casefold() != "local":
            # SecretGuard ran first and held or released secret spans. Egress still
            # reviews personal-data spans independently.
            kinds = {kind for kind, _ in _PATTERNS} - SECRET_TYPES
        matches = outbound_findings(call.outgoing_text, kinds=kinds,
                                    include_entropy=action != "redact" or self.secret_guarded)
        if not matches:
            return PROCEED
        counts = dict(Counter(kind for _, _, kind in matches))
        summary = {"step_id": call.step_id, "attempt": call.attempt, "action": action, "findings": counts}
        digest = hashlib.sha256(call.outgoing_text.encode("utf-8")).hexdigest()
        if action == "redact":
            if call.replace_outgoing is None:
                raise EgressBlocked("Outbound text cannot be redacted")
            call.replace_outgoing(redact(call.outgoing_text, matches))
            if self.emit:
                self.emit("egress_redacted", summary)
            return PROCEED
        if action == "block":
            if self.emit:
                self.emit("egress_blocked", summary)
            return Stop("egress_blocked", "Outbound content was blocked by the egress policy", details={"findings": counts})
        if action == "escalate":
            identity = _identity(call, digest)
            approvals: dict[str, Mapping[str, Any]] = {}
            spent: set[str] = set()
            for event in state.get("events") or ():
                payload = event.get("payload") or {}
                approval_id = payload.get("approval_id")
                if not isinstance(approval_id, str) or not approval_id:
                    continue
                if event.get("event_type") == EVENT_RELEASED:
                    spent.add(approval_id)
                elif event.get("event_type") == EVENT_APPROVED and all(payload.get(k) == v for k, v in identity.items()):
                    approvals[approval_id] = payload
            for approval_id in approvals:
                if approval_id not in spent:
                    if self.emit is None:
                        raise EgressBlocked("Cannot record egress approval use")
                    self.emit(EVENT_RELEASED, {**identity, "approval_id": approval_id})
                    return PROCEED
            return Pause(WaitingReason.EGRESS_REVIEW.value,
                         {**identity, "findings": counts}, "Outbound content needs a person's review")
        return Stop("egress_blocked", "Unknown egress action")
