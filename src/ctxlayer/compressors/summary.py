"""One model call that summarises the transcript, with one retry if the summary comes out long.

The transcript is untrusted. It goes between tags named after a hash of its own text, so it
cannot hold the closing tag that ends its data block, and the same transcript always builds the
same request, which replay needs.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from importlib.resources import files

from ctxlayer.compressors.base import (
    Body,
    CompressionResult,
    Frame,
    compress_within,
    register,
)
from ctxlayer.errors import BudgetError, CtxError, ProviderError
from ctxlayer.providers.base import DEFAULT_MODEL, ModelProvider, ModelRequest, ModelResponse
from ctxlayer.tokens import TokenCounter
from ctxlayer.types import Budget, Transcript

MAX_INPUT_TOKENS = 150_000
OVERRUN_PERCENT = 5  # the harness cuts a packet further over its budget than this


class Summary:
    name = "summary"

    def __init__(
        self,
        counter: TokenCounter,
        provider: ModelProvider | None = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        self.counter = counter
        self.provider = provider  # None is enough for a source that fits
        self.model = model

    def compress(
        self, transcript: Transcript, budget: Budget, *, pins: Sequence[str] = ()
    ) -> CompressionResult:
        def shrink(frame: Frame) -> Body:
            source = transcript.render()
            source_tokens = frame.counter.count(source)
            if source_tokens > MAX_INPUT_TOKENS:
                raise BudgetError(
                    f"the transcript is {source_tokens} tokens; summary takes at most "
                    f"{MAX_INPUT_TOKENS}. Split it and compress each part."
                )
            if not frame.room:
                raise BudgetError("the pins leave no room for a summary")

            def size(text: str) -> int:
                return frame.counter.count(frame.join(text))

            def too_long(tokens: int) -> bool:
                return tokens * 100 > frame.budget.max_tokens * (100 + OVERRUN_PERCENT)

            system = files("ctxlayer").joinpath("prompts", "summary.md").read_bytes().decode()
            marker = hashlib.sha256(source.encode(errors="surrogatepass")).hexdigest()[:16]
            prompt = (
                f"<transcript-{marker}>\n{source}\n</transcript-{marker}>\n\n"
                f"Write the summary in at most {frame.room} tokens."
            )
            reply = self._ask(system, prompt)
            text, usage = reply.text.strip(), reply.usage
            measured = size(text)
            if not too_long(measured):
                return Body(text, usage)

            # The pins' share of the output is not the model's to shorten.
            measured -= frame.budget.max_tokens - frame.room
            reply = self._ask(
                system,
                f"{prompt}\nA summary written for this request measured {measured} tokens, which "
                f"is too long. Write a shorter version, at most {frame.room} tokens.",
            )
            text = reply.text.strip()
            warnings = ("over_budget",) if too_long(size(text)) else ()
            return Body(text, usage + reply.usage, warnings=warnings)

        return compress_within(transcript, budget, pins, self.counter, shrink)

    def _ask(self, system: str, prompt: str) -> ModelResponse:
        if self.provider is None:
            raise CtxError("summary needs a model provider")
        reply = self.provider.complete(ModelRequest(system, prompt, self.model, tag=self.name))
        if not reply.text.strip():
            raise ProviderError("the model returned an empty summary")
        return reply


def _one_call(transcript: Transcript, counter: TokenCounter) -> int:
    return 1


register(
    "summary",
    lambda resources: Summary(resources.counter, resources.provider, resources.model),
    _one_call,
)
