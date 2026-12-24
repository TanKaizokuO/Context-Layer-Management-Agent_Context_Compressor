"""Live calls through the Anthropic API with the official SDK, billed to an API key.

The SDK is the optional `anthropic` extra, so it is imported only when the provider is used.
The key comes from `ANTHROPIC_API_KEY` alone and is blanked out of every reply and error text.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from ctxlayer.errors import ProviderError, QuotaError
from ctxlayer.eval.pricing import cost_usd
from ctxlayer.providers.base import ModelRequest, ModelResponse
from ctxlayer.types import Usage

KEY_VARIABLE = "ANTHROPIC_API_KEY"
TIMEOUT_S = 180.0
# Thinking counts toward this cap. Much larger values make the SDK insist on streaming.
MAX_TOKENS = 16_000


class _Transient(ProviderError):
    """A dropped connection, a timeout or a server error. Worth one retry."""


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self, *, http_client: Any = None, timeout_s: float = TIMEOUT_S, max_tokens: int = MAX_TOKENS
    ) -> None:
        """`http_client` replaces the SDK's HTTP client; tests pass a mock transport."""
        try:
            import anthropic
        except ImportError as error:
            raise ProviderError(
                "the anthropic provider needs the 'anthropic' extra: "
                "uv sync --extra anthropic, or pip install 'ctxlayer[anthropic]'"
            ) from error
        key = os.environ.get(KEY_VARIABLE, "").strip()
        if not key:
            raise ProviderError(f"{KEY_VARIABLE} is not set")
        if not (key.isascii() and key.isprintable()):
            # The HTTP library would quote the whole header in its error.
            raise ProviderError(f"{KEY_VARIABLE} holds characters that no API key has")
        self._key = key
        # The SDK's own retries would not be counted by CallBudget, so they are off.
        self._client: Any = anthropic.Anthropic(
            api_key=key, max_retries=0, timeout=timeout_s, http_client=http_client
        )
        self.max_tokens = max_tokens
        self.on_retry: Callable[[], None] | None = None

    def complete(self, request: ModelRequest) -> ModelResponse:
        try:
            return self._attempt(request)
        except _Transient:
            if self.on_retry is not None:
                self.on_retry()
            response = self._attempt(request)
            return replace(response, usage=replace(response.usage, calls=2))

    def _clean(self, text: str) -> str:
        return text.replace(self._key, "[redacted]")

    def _short(self, error: Exception) -> str:
        # Redact before cutting, so that no part of the key survives at the end.
        return " ".join(self._clean(str(error)).split())[:500]

    def _attempt(self, request: ModelRequest) -> ModelResponse:
        import anthropic

        params: dict[str, Any] = {
            "model": request.model,
            "max_tokens": self.max_tokens,
            "system": request.system,
            "messages": [{"role": "user", "content": request.prompt}],
        }
        if request.schema is not None:
            params["output_config"] = {"format": {"type": "json_schema", "schema": request.schema}}
        started = time.monotonic()
        # `from None` everywhere: the SDK error holds the request, and with it the key.
        try:
            message = self._client.messages.create(**params)
        except anthropic.RateLimitError as error:
            wait = error.response.headers.get("retry-after")
            when = f"retry after {wait} s" if wait else "no retry-after header"
            raise QuotaError(
                self._clean(f"Anthropic API limit reached ({when}): {self._short(error)}")
            ) from None
        except (anthropic.APIConnectionError, anthropic.InternalServerError) as error:
            raise _Transient(f"Anthropic API call failed: {self._short(error)}") from None
        except anthropic.AnthropicError as error:
            raise ProviderError(f"Anthropic API call failed: {self._short(error)}") from None
        return self._response(request, message, time.monotonic() - started)

    def _response(self, request: ModelRequest, message: Any, latency_s: float) -> ModelResponse:
        # Anything but a finished turn (refusal, max_tokens, ...) may be cut off or off-schema.
        if message.stop_reason != "end_turn":
            raise ProviderError(
                f"the API reply stopped with {message.stop_reason!r}, not 'end_turn'; not used"
            )
        text = self._clean("".join(block.text for block in message.content if block.type == "text"))
        data = None
        if request.schema is not None:
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                raise ProviderError("the API reply is not the JSON that was asked for") from None
        tokens = message.usage
        input_tokens = (
            tokens.input_tokens
            + (tokens.cache_creation_input_tokens or 0)
            + (tokens.cache_read_input_tokens or 0)
        )
        usage = Usage(
            calls=1,
            input_tokens=input_tokens,
            output_tokens=tokens.output_tokens,
            latency_s=latency_s,
            # 0.0 means no estimate, as when the CLI reports no cost.
            cost_usd_est=cost_usd(request.model, input_tokens, tokens.output_tokens) or 0.0,
        )
        return ModelResponse(text, data, usage, request.model, self.name)
