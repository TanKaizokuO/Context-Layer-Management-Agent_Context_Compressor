"""The compressor contract, the shared budget and pin handling, and the registry."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from ctxlayer.errors import BudgetError, CtxError
from ctxlayer.providers.base import DEFAULT_MODEL, ModelProvider
from ctxlayer.tokens import TokenCounter
from ctxlayer.types import Budget, Transcript, Usage

DEFAULT_SEED = 7


@dataclass(frozen=True)
class Dropped:
    """Something from the source that is not, or not wholly, in the output."""

    id: str  # a turn id, or a fact id
    reason: str
    text: str = ""


@dataclass(frozen=True)
class CompressionResult:
    text: str
    source_tokens: int
    output_tokens: int
    usage: Usage = Usage()
    dropped: tuple[Dropped, ...] = ()
    warnings: tuple[str, ...] = ()
    meta: Mapping[str, Any] = field(default_factory=dict)


class Compressor(Protocol):
    name: str

    def compress(
        self, transcript: Transcript, budget: Budget, *, pins: Sequence[str] = ()
    ) -> CompressionResult: ...


@dataclass(frozen=True)
class Frame:
    """The room a compressor has: the budget, with the pins already at the top of it."""

    header: str  # the pins, "" without any
    budget: Budget
    counter: TokenCounter

    def join(self, body: str) -> str:
        return "\n".join(part for part in (self.header, body) if part)

    def fits(self, body: str) -> bool:
        return self.counter.count(self.join(body)) <= self.budget.max_tokens

    @property
    def room(self) -> int:
        """Tokens left for the body, for a compressor that must state a target."""
        used = self.counter.count(self.header + "\n") if self.header else 0
        return max(0, self.budget.max_tokens - used)


@dataclass(frozen=True)
class Body:
    """What a compressor produces under the pins."""

    text: str
    usage: Usage = Usage()
    dropped: tuple[Dropped, ...] = ()
    warnings: tuple[str, ...] = ()
    meta: Mapping[str, Any] = field(default_factory=dict)


def compress_within(
    transcript: Transcript,
    budget: Budget,
    pins: Sequence[str],
    counter: TokenCounter,
    shrink: Callable[[Frame], Body],
) -> CompressionResult:
    """What every compressor shares. `shrink` runs only when the source does not fit.

    Pins are copied word for word to the top. A source that fits under them is returned
    unchanged, with `meta.passthrough`. The output of `shrink` is not cut here: the harness
    measures it and truncates an overrun.
    """
    header = "\n".join(pins)
    if counter.count(header) > budget.max_tokens:
        raise BudgetError(
            f"pins take {counter.count(header)} tokens; the budget is {budget.max_tokens}"
        )
    frame = Frame(header, budget, counter)
    source = transcript.render()
    body = Body(source, meta={"passthrough": True}) if frame.fits(source) else shrink(frame)
    text = frame.join(body.text)
    return CompressionResult(
        text=text,
        source_tokens=counter.count(source),
        output_tokens=counter.count(text),
        usage=body.usage,
        dropped=body.dropped,
        warnings=body.warnings,
        meta=body.meta,
    )


# The registry


@dataclass(frozen=True)
class Resources:
    """What a factory may give its compressor. The benchmark's probes are not among them."""

    counter: TokenCounter
    provider: ModelProvider | None = None
    model: str = DEFAULT_MODEL
    seed: int = DEFAULT_SEED


def no_calls(transcript: Transcript, counter: TokenCounter) -> int:
    return 0


@dataclass(frozen=True)
class CompressorSpec:
    factory: Callable[[Resources], Compressor]
    calls: Callable[[Transcript, TokenCounter], int] = no_calls
    """Model calls expected to compress one transcript that does not fit, retries excluded."""


REGISTRY: dict[str, CompressorSpec] = {}


def register(
    name: str,
    factory: Callable[[Resources], Compressor],
    calls: Callable[[Transcript, TokenCounter], int] = no_calls,
) -> None:
    if name in REGISTRY or name in ("full", "none"):  # the two control conditions
        raise CtxError(f"compressor name is taken: {name}")
    REGISTRY[name] = CompressorSpec(factory, calls)


def spec_for(name: str) -> CompressorSpec:
    try:
        return REGISTRY[name]
    except KeyError:
        known = ", ".join(sorted(REGISTRY))
        raise CtxError(f"unknown compressor {name!r}; known: {known}") from None
