"""Errors that ctxlayer raises. The CLI maps every `CtxError` to exit code 2."""


class CtxError(Exception):
    """Base class for expected ctxlayer failures."""


class TranscriptError(CtxError):
    """A transcript could not be read or is invalid."""


class BudgetError(CtxError):
    """A token budget is invalid or cannot be met."""


class ProviderError(CtxError):
    """A model provider call failed."""


class QuotaError(ProviderError):
    """A rate limit or usage limit was hit. Stop; do not retry."""


class CallBudgetExceeded(CtxError):
    """The next model call would go over the `--max-calls` cap."""


class DatasetError(CtxError):
    """Benchmark data is missing, invalid or changed."""


class PathError(CtxError):
    """A memory path was rejected."""
