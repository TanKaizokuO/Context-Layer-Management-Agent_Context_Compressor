"""Check every fact against the turns it cites, then settle which facts replace which. No model."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import cache

from ctxlayer.errors import CtxError
from ctxlayer.ledger.model import DroppedFact, Fact
from ctxlayer.types import Transcript

# A whole number token: digits with thousands separators, then any decimal or version parts.
_NUMBER = re.compile(r"(?<!\d)(?:\d\d?\d?(?:,\d\d\d)+(?!\d)|\d+)(?:\.\d+)*")


@dataclass(frozen=True)
class Verified:
    facts: tuple[Fact, ...]
    """The facts that passed, in input order, with `status` and `superseded_by` settled."""
    dropped: tuple[DroppedFact, ...]
    warnings: tuple[str, ...]


def normalise(text: str) -> str:
    """Case and whitespace folded, the only differences a quote may have from its turn."""
    return " ".join(text.split()).casefold()


def numbers(text: str) -> set[str]:
    return {token.replace(",", "") for token in _NUMBER.findall(text)}


def _failure(
    fact: Fact,
    turns: dict[str, str],
    folded: Callable[[str], str],
    counted: Callable[[str], set[str]],
) -> str | None:
    if not fact.source_turns or any(turn not in turns for turn in fact.source_turns):
        return "unknown_turn"
    quote = normalise(fact.quote)
    if not quote or not any(quote in folded(turn) for turn in fact.source_turns):
        return "unverified_quote"
    needed = numbers(fact.text)
    if needed and not needed <= set().union(*map(counted, fact.source_turns)):
        return "unverified_number"
    return None


def cycles(links: dict[str, str]) -> list[list[str]]:
    """Every loop in `old id -> replacing id`; each fact has at most one outgoing link."""
    found = []
    done: set[str] = set()
    for start in links:
        path: dict[str, int] = {}
        node: str | None = start
        while node is not None and node not in done and node not in path:
            path[node] = len(path)
            node = links.get(node)
        if node is not None and node in path:
            found.append(list(path)[path[node] :])
        done.update(path)
    return found


def verify(facts: Sequence[Fact], transcript: Transcript) -> Verified:
    """A fact that fails is dropped with its reason.

    A supersede link holds only if both facts passed and it is not part of a cycle. An ignored
    link leaves the older fact active, with a warning.
    """
    ids = {fact.id for fact in facts}
    if len(ids) != len(facts):
        raise CtxError("two facts have the same id")
    turns = {turn.id: turn.content for turn in transcript.turns}

    # Each cited turn is read once, however many facts cite it.
    @cache
    def folded(turn: str) -> str:
        return normalise(turns[turn])

    @cache
    def counted(turn: str) -> set[str]:
        return numbers(turns[turn])

    kept: dict[str, Fact] = {}
    dropped = []
    for fact in facts:
        reason = _failure(fact, turns, folded, counted)
        if reason is None:
            kept[fact.id] = fact
        else:
            dropped.append(DroppedFact(fact.id, reason, fact.text))

    warnings = []
    links: dict[str, str] = {}
    ignored: list[str] = []
    for fact in kept.values():
        newer = fact.superseded_by
        if newer is None:
            continue
        if newer in kept:
            links[fact.id] = newer
            continue
        why = "was dropped" if newer in ids else "is unknown"
        warnings.append(f"{fact.id} stays active: {newer}, which supersedes it, {why}")
        ignored.append(fact.id)
    for cycle in cycles(links):
        warnings.append(f"supersede cycle ignored, all stay active: {', '.join(cycle)}")
        ignored += cycle
        for node in cycle:
            del links[node]

    for node in ignored:
        kept[node] = replace(kept[node], status="active", superseded_by=None)
    for node in links:
        kept[node] = replace(kept[node], status="superseded")
    return Verified(tuple(kept.values()), tuple(dropped), tuple(warnings))
