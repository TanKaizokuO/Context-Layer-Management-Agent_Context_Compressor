"""Baselines that need no model: keep the newest text, or keep random whole turns."""

from __future__ import annotations

import random
from collections.abc import Sequence

from ctxlayer.compressors.base import (
    DEFAULT_SEED,
    Body,
    CompressionResult,
    Dropped,
    Frame,
    compress_within,
    register,
)
from ctxlayer.tokens import TokenCounter
from ctxlayer.types import Budget, Transcript


def _rendered_turns(transcript: Transcript) -> list[str]:
    """Each turn as `Transcript.render` writes it; joined by newlines they are the source."""
    return [Transcript(transcript.id, (turn,)).render() for turn in transcript.turns]


class TruncateRecent:
    """The longest end of the rendered transcript that fits. It may start inside a turn."""

    name = "truncate_recent"

    def __init__(self, counter: TokenCounter) -> None:
        self.counter = counter

    def compress(
        self, transcript: Transcript, budget: Budget, *, pins: Sequence[str] = ()
    ) -> CompressionResult:
        def shrink(frame: Frame) -> Body:
            source = transcript.render()
            # Search for the earliest start that fits. `high` only ever takes a start that
            # fits (the empty end does), so the result fits even if a count is not monotonic.
            low, high = 0, len(source)
            while low < high:
                middle = (low + high) // 2
                if frame.fits(source[middle:]):
                    high = middle
                else:
                    low = middle + 1

            dropped = []
            start = 0
            for turn, line in zip(transcript.turns, _rendered_turns(transcript), strict=True):
                if start + len(line) <= high:
                    dropped.append(Dropped(turn.id, "budget"))
                elif start < high:
                    dropped.append(Dropped(turn.id, "partly_cut"))
                start += len(line) + 1
            return Body(source[high:], dropped=tuple(dropped))

        return compress_within(transcript, budget, pins, self.counter, shrink)


class RandomTurns:
    """Whole turns in a seeded random order, each kept if it still fits, shown in source order."""

    name = "random_turns"

    def __init__(self, counter: TokenCounter, seed: int = DEFAULT_SEED) -> None:
        self.counter = counter
        self.seed = seed

    def compress(
        self, transcript: Transcript, budget: Budget, *, pins: Sequence[str] = ()
    ) -> CompressionResult:
        def shrink(frame: Frame) -> Body:
            lines = _rendered_turns(transcript)
            order = list(range(len(lines)))
            random.Random(f"{self.seed}:{transcript.id}").shuffle(order)
            kept: list[int] = []
            for index in order:
                candidate = sorted([*kept, index])
                # A turn too big for the room left is skipped, not the end of the search:
                # stopping there would waste budget and weaken the baseline.
                if frame.fits("\n".join(lines[i] for i in candidate)):
                    kept = candidate
            dropped = tuple(
                Dropped(turn.id, "budget")
                for index, turn in enumerate(transcript.turns)
                if index not in kept
            )
            return Body("\n".join(lines[i] for i in kept), dropped=dropped)

        return compress_within(transcript, budget, pins, self.counter, shrink)


register("truncate_recent", lambda resources: TruncateRecent(resources.counter))
register("random_turns", lambda resources: RandomTurns(resources.counter, resources.seed))
