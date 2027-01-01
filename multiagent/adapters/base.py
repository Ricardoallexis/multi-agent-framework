from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from ..catalog import ModelSpec
from ..routing_policy import EFFORT_LEVELS


@dataclass
class LLMResponse:
    parsed: BaseModel
    raw_text: str
    provider: str
    model: str
    model_digest: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    sources: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


def cached_tokens(usage: Any, *paths: str) -> int | None:
    """Cached prompt tokens a provider reported, or None when it reported none.

    Each path is dotted (``"input_tokens_details.cached_tokens"``) and read from an object or a dict; the first one
    that holds a non-negative integer wins. Used only to record what the response already says: no extra API call.
    """
    if usage is None:
        return None
    for path in paths:
        value: Any = usage
        for part in path.split("."):
            value = value.get(part) if isinstance(value, dict) else getattr(value, part, None)
            if value is None:
                break
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return None


class ProviderTries(threading.local):
    """What the provider answered to each try of one call, in the thread that makes it (USO-T22).

    An SDK repeats some requests by itself and tells only the last answer. A refusal costs nothing, but only when every
    try was refused: one that timed out or failed inside the provider may have been charged.
    """

    sent = 0
    refused = 0
    last_refused = False

    def start(self) -> None:
        self.sent = self.refused = 0
        self.last_refused = False

    def hooks(self) -> dict[str, list[Any]]:
        """The ``event_hooks`` of the ``httpx.Client`` of the SDK."""
        return {"request": [self._request], "response": [self._response]}

    def _request(self, _request: Any) -> None:
        self.sent += 1
        self.last_refused = False

    def _response(self, response: Any) -> None:
        self.last_refused = is_refusal(response.status_code)
        # A redirect generates nothing either: what counts is the answer of the address it leads to.
        self.refused += self.last_refused or response.has_redirect_location

    @property
    def all_refused(self) -> bool:
        """True also when nothing was counted: nothing was sent, or the client is not one the adapter built."""
        return self.sent == self.refused


def is_refusal(status: Any) -> bool:
    """A 4xx answer: nothing was generated. A 408 is a timeout, and then nobody knows."""
    return type(status) is int and 400 <= status < 500 and status != 408


@dataclass(frozen=True)
class EffortTranslation:
    """What one provider does with a requested reasoning effort.

    ``requested`` is the step's effort (None when none was asked for). ``applied`` is
    True only when the provider call carries a matching setting; ``setting`` holds
    those provider parameters (``None`` when the effort is ignored) and ``note`` says
    why it was ignored. An unsupported effort never fails the call.
    """

    requested: str | None
    applied: bool = False
    setting: dict[str, Any] | None = None
    note: str | None = None

    def metadata(self) -> dict[str, Any]:
        """Entries for ``LLMResponse.metadata``; empty when no effort was requested."""
        if self.requested is None:
            return {}
        return {
            "effort_requested": self.requested,
            "effort_applied": self.applied,
            "effort_setting": dict(self.setting) if self.setting is not None else None,
            "effort_note": self.note,
        }


def ignored_effort(effort: str | None, note: str) -> EffortTranslation:
    """Translation for a provider (or model) that cannot express ``effort``."""
    return EffortTranslation(effort, False, None, note)


class LLMAdapter(ABC):
    provider: str

    @abstractmethod
    def generate_structured(self, *, spec: ModelSpec, prompt: str, output_schema: type[BaseModel], requires_web: bool = False,
                            effort: str | None = None) -> LLMResponse:
        """Return one structured response.

        ``effort`` (one of ``EFFORT_LEVELS``, or None for the provider default) is
        translated by :meth:`translate_effort`; callers pass it only when set.
        """
        raise NotImplementedError

    def translate_effort(self, spec: ModelSpec, effort: str | None) -> EffortTranslation:
        """Pure mapping from a generic effort to this provider's request setting.

        The default ignores every effort; adapters that can express it override this
        and use the result to build their request, so the request and the record agree.
        """
        if effort is None:
            return EffortTranslation(None)
        if effort not in EFFORT_LEVELS:
            return ignored_effort(effort, "unknown_effort")
        return ignored_effort(effort, "provider_does_not_support_effort")

    @abstractmethod
    def health(self) -> dict[str, Any]:
        raise NotImplementedError
