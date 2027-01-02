from datetime import datetime


class MultiAgentError(Exception):
    """Base error for the multi-agent backend."""


class ProviderUnavailable(MultiAgentError):
    def __init__(self, message: str, *, retry_at: datetime | None = None):
        super().__init__(message)
        self.retry_at = retry_at


class ProviderRefused(ProviderUnavailable):
    """Nothing was generated, so nothing is charged: the provider is off, has no key or package, or refused the request."""


class AuthenticationError(MultiAgentError):
    pass


class ModelUnavailable(MultiAgentError):
    pass


class QuotaExceeded(MultiAgentError):
    def __init__(self, message: str, *, retry_at: datetime | None = None):
        super().__init__(message)
        self.retry_at = retry_at


class LimitAfterFailure(QuotaExceeded):
    """The limit answered a repeated try of a call whose earlier try failed, so that one may have been charged."""


class RateLimitExceeded(MultiAgentError):
    def __init__(self, message: str, *, retry_at: datetime | None = None):
        super().__init__(message)
        self.retry_at = retry_at


class ProviderRequestError(MultiAgentError):
    """The provider responded but rejected the request or payload."""


class StructuredOutputError(MultiAgentError):
    pass


class ContextBudgetError(MultiAgentError):
    pass


class EscalationBlocked(MultiAgentError):
    """A step failed on the quality of its output and cannot be escalated (ECO-T06).

    The message says why (ceiling, no eligible model at the next level, an exhausted budget, ...) and,
    where only a person can unblock the step, asks for human intervention. ``code`` is the stable reason
    recorded in the ``escalation_blocked`` run event.
    """

    def __init__(self, message: str, *, code: str = "escalation_blocked", reason_codes: tuple[str, ...] = ()):
        super().__init__(message)
        self.code = code
        self.reason_codes = tuple(reason_codes)


class BudgetExceeded(MultiAgentError):
    pass


class InvalidStateTransition(MultiAgentError):
    pass


class RunMovedOn(InvalidStateTransition):
    """The process that executes a run comes late: another one took it for dead and goes on with the run, or a person has
    already answered. Nothing of what it still had to record is recorded, and it leaves the run as it is (ORQ-T82)."""


class IdempotencyConflict(MultiAgentError):
    pass


class ValidationFailed(MultiAgentError):
    pass


class HumanSubmissionError(MultiAgentError):
    pass


class HumanWaitChanged(HumanSubmissionError):
    """The run does not wait for the human step the answer was written for: another decision came first."""
