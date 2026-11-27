"""Error taxonomy shared by all components (docs/M1_CONTRACTS.md).

The stage executor retries TransientError with backoff (R-10-4) and fails the
job immediately on PermanentError.
"""


class SfmhError(Exception):
    """Base class for harness errors."""


class TransientError(SfmhError):
    """Temporary failure (network, timeout, model rate limit). Retry later."""


class UsageLimitError(TransientError):
    """Model-side usage limit detected; also a signal to stop new work (R-15-4)."""


class PermanentError(SfmhError):
    """Failure that retrying will not fix (bad input, invariant violation)."""


class SchemaError(PermanentError):
    """Model output failed schema validation after the allowed regeneration (R-15-5)."""


class BudgetExceeded(PermanentError):
    """A search/fetch would exceed the job budget or eat the harm reservation (R-6-16)."""


class MergeRejected(PermanentError):
    """A CKG diff violated an integration check; nothing was merged (R-2-4)."""


class GateBlocked(SfmhError):
    """Gate still failing after the allowed repairs (R-9-9). Job -> GATE_BLOCKED."""
