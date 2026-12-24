"""The fact ledger: a model proposes facts, code checks them and packs those that fit."""

from __future__ import annotations

from collections.abc import Sequence

from ctxlayer.compressors.base import (
    Body,
    CompressionResult,
    Dropped,
    Frame,
    Resources,
    compress_within,
    register,
)
from ctxlayer.errors import CtxError
from ctxlayer.ledger.extract import chunks, extract
from ctxlayer.ledger.pack import pack
from ctxlayer.tokens import TokenCounter
from ctxlayer.types import Budget, Transcript


class Ledger:
    """`dropped` holds fact ids. It cannot list a fact the model never extracted."""

    name = "ledger"

    def __init__(self, resources: Resources) -> None:
        self.resources = resources

    def compress(
        self, transcript: Transcript, budget: Budget, *, pins: Sequence[str] = ()
    ) -> CompressionResult:
        resources = self.resources

        def shrink(frame: Frame) -> Body:
            if resources.provider is None:
                raise CtxError("ledger needs a model provider")
            extraction = extract(
                transcript, resources.provider, resources.counter, model=resources.model
            )
            packet = pack(extraction.facts, transcript, frame.fits)
            return Body(
                packet.text,
                usage=extraction.usage,
                dropped=tuple(Dropped(item.id, item.reason, item.text) for item in packet.dropped),
                warnings=extraction.warnings + packet.warnings,
            )

        return compress_within(transcript, budget, pins, resources.counter, shrink)


def _calls(transcript: Transcript, counter: TokenCounter) -> int:
    return len(chunks(transcript, counter))


register("ledger", Ledger, _calls)
