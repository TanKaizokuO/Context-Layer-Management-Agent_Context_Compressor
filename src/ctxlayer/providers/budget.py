"""A hard cap on model calls."""

from __future__ import annotations

from ctxlayer.errors import BudgetError, CallBudgetExceeded
from ctxlayer.providers.base import ModelProvider, ModelRequest, ModelResponse, RetryingProvider
from ctxlayer.providers.replay import ReplayProvider


class CallBudget:
    """Allow `max_calls` attempts, retries included. Failed calls count too."""

    def __init__(self, provider: ModelProvider, max_calls: int) -> None:
        if max_calls < 0:
            raise BudgetError(f"--max-calls must not be negative: {max_calls}")
        if isinstance(provider, ReplayProvider):
            # The other order would count hits and miss the live provider's retries.
            raise BudgetError("put CallBudget inside ReplayProvider, around the live provider")
        self.provider = provider
        self.max_calls = max_calls
        self.calls = 0
        if isinstance(provider, RetryingProvider):
            provider.on_retry = self._charge

    @property
    def name(self) -> str:
        return self.provider.name

    def _charge(self) -> None:
        if self.calls >= self.max_calls:
            raise CallBudgetExceeded(f"call cap reached: {self.max_calls} model calls allowed")
        self.calls += 1

    def complete(self, request: ModelRequest) -> ModelResponse:
        self._charge()
        return self.provider.complete(request)
