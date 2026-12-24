"""Keep the sentences and lines that score best: TF-IDF, with bonuses for digits, identifiers
and paths. No model, standard library only, the same output for the same input.

A baseline, and what to choose where LLMLingua-2 cannot run. Nothing switches to it on its own.
"""

from __future__ import annotations

import math
import re
from bisect import insort
from collections import Counter
from collections.abc import Sequence
from time import perf_counter

from ctxlayer.compressors.base import (
    Body,
    CompressionResult,
    Dropped,
    Frame,
    compress_within,
    register,
)
from ctxlayer.tokens import TokenCounter
from ctxlayer.types import Budget, Transcript, Turn, Usage

# The space after a sentence. A list number that opens a line ("2. ") does not end one.
SENTENCE_END = re.compile(r"(?<=[.!?])(?<!^\d\.)(?<!^\d\d\.)\s+")
WORD = re.compile(r"\w+")
BONUSES = (
    re.compile(r"\d"),
    # snake_case, camelCase, PascalCase, ABC-123, call()
    re.compile(r"\w_\w|\b[A-Za-z][a-z]+[A-Z]\w*|\b[A-Z]{2,}-\d|\w\("),
    # /a/path, dir/dir/, dir/file.ext, file.ext
    re.compile(r"(?<!\S)[~.]{0,2}/\w|[\w.-]+/[\w.-]+/|/[\w-]+\.\w|\b[\w-]{2,}\.[a-z]{1,5}\b"),
)
BONUS = 1.0
# How much less joined text can count than its parts counted one by one.
SLACK = 4


def _units(content: str) -> list[str]:
    """The sentences and lines of a turn that hold at least one word."""
    return [
        part.strip()
        for line in content.split("\n")
        for part in SENTENCE_END.split(line.strip())
        if WORD.search(part)
    ]


def _scores(texts: Sequence[str]) -> list[float]:
    """The mean inverse document frequency of a unit's words, plus its bonuses."""
    words = [WORD.findall(text.casefold()) for text in texts]
    seen_in = Counter(word for found in words for word in set(found))
    weight = {word: math.log((1 + len(texts)) / (1 + n)) + 1 for word, n in seen_in.items()}
    return [
        sum(weight[word] for word in found) / len(found)
        + BONUS * sum(1 for pattern in BONUSES if pattern.search(text))
        for text, found in zip(texts, words, strict=True)
    ]


def _head(turn: Turn) -> str:
    return f"[{turn.id} {turn.role}] "


class Extractive:
    """Whole sentences and lines, best first while they fit, shown in source order."""

    name = "extractive"

    def __init__(self, counter: TokenCounter) -> None:
        self.counter = counter

    def compress(
        self, transcript: Transcript, budget: Budget, *, pins: Sequence[str] = ()
    ) -> CompressionResult:
        def shrink(frame: Frame) -> Body:
            started = perf_counter()
            turns = transcript.turns
            units = [(at, text) for at, turn in enumerate(turns) for text in _units(turn.content)]
            scores = _scores([text for _, text in units])

            def render(chosen: Sequence[int]) -> str:
                lines = []
                last = -1
                for index in chosen:
                    at, text = units[index]
                    lines.append(text if at == last else _head(turns[at]) + text)
                    last = at
                return "\n".join(lines)

            kept: list[int] = []
            texts: set[str] = set()  # a repeated line is worth its room once
            opened: set[int] = set()
            used = frame.counter.count(frame.header)
            limit = frame.budget.max_tokens
            # Best first; of equals, the newer one.
            for index in sorted(range(len(units)), key=lambda i: (-scores[i], -i)):
                at, text = units[index]
                if text in texts:
                    continue
                addition = text if at in opened else _head(turns[at]) + text
                # Cheap refusal, so that the whole text is not counted for every unit.
                if used + frame.counter.count(addition) > limit + SLACK:
                    continue
                insort(kept, index)
                size = frame.counter.count(frame.join(render(kept)))
                if size > limit:
                    kept.remove(index)
                    continue
                used = size
                texts.add(text)
                opened.add(at)

            total = Counter(at for at, _ in units)
            have = Counter(units[index][0] for index in kept)
            dropped = tuple(
                Dropped(turn.id, "partly_cut" if have[at] else "budget")
                for at, turn in enumerate(turns)
                if not have[at] or have[at] < total[at]
            )
            usage = Usage(latency_s=perf_counter() - started)
            return Body(render(kept), usage=usage, dropped=dropped)

        return compress_within(transcript, budget, pins, self.counter, shrink)


register("extractive", lambda resources: Extractive(resources.counter))
