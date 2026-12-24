"""Turn verified facts into a packet that fits. No model.

The packet's dropped list cannot name a fact that was never extracted.
"""

from __future__ import annotations

from bisect import bisect
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ctxlayer.ledger.model import DroppedFact, Fact
from ctxlayer.ledger.verify import normalise, verify
from ctxlayer.types import Transcript

KIND_ORDER = ("constraint", "decision", "state", "value", "preference", "other", "open_item")


@dataclass(frozen=True)
class Packet:
    text: str
    dropped: tuple[DroppedFact, ...]
    """Every given fact that is not in `text`, with the reason."""
    warnings: tuple[str, ...]


def _one_line(text: str) -> str:
    # A newline inside a fact would let it pose as further lines of the packet.
    return " ".join(text.split())


def pack(facts: Sequence[Fact], transcript: Transcript, fits: Callable[[str], bool]) -> Packet:
    """Verify, then take facts by priority, kind and recency while `fits` allows the text.

    Constraints are printed first and open items last, where a reader attends most. A superseded
    fact is never printed, nor is an unlinked copy of it that is no newer than its replacement.
    """
    checked = verify(facts, transcript)
    position = {turn.id: index for index, turn in enumerate(transcript.turns)}

    def latest(fact: Fact) -> int:
        return max(position[turn] for turn in fact.source_turns)

    by_id = {fact.id: fact for fact in checked.facts}
    dropped = list(checked.dropped)
    replaced: dict[str, int] = {}  # a superseded statement -> the turn its replacement came at
    for fact in checked.facts:
        if fact.status == "active":
            continue
        dropped.append(DroppedFact(fact.id, "superseded", fact.text))
        newer = fact if fact.superseded_by is None else by_id[fact.superseded_by]
        old = normalise(fact.text)
        if newer is fact or normalise(newer.text) != old:
            replaced[old] = max(replaced.get(old, -1), latest(newer))

    groups: dict[tuple[str, str], list[Fact]] = {}  # exact duplicates share a line
    for fact in checked.facts:
        if fact.status != "active":
            continue
        if latest(fact) <= replaced.get(normalise(fact.text), -1):
            dropped.append(DroppedFact(fact.id, "superseded", fact.text))
        else:
            groups.setdefault((fact.kind, _one_line(fact.text)), []).append(fact)

    entries = []
    for index, ((kind, text), group) in enumerate(groups.items()):
        sources = sorted(
            {turn for fact in group for turn in fact.source_turns}, key=position.__getitem__
        )
        priority = min(fact.priority for fact in group)
        rank = (priority, KIND_ORDER.index(kind), -position[sources[-1]], index)
        line = f"- [{kind}] {text} ({', '.join(map(_one_line, sources))})"
        entries.append((rank, line, kind, group))

    chosen: list[tuple[tuple[int, ...], str]] = []  # kept in printing order
    for rank, line, kind, group in sorted(entries, key=lambda entry: entry[0]):
        band = 0 if kind == "constraint" else 2 if kind == "open_item" else 1
        item = ((band, *rank), line)
        at = bisect(chosen, item)
        chosen.insert(at, item)
        if not fits("\n".join(text for _, text in chosen)):
            del chosen[at]
            dropped += [DroppedFact(fact.id, "budget", fact.text) for fact in group]

    return Packet("\n".join(text for _, text in chosen), tuple(dropped), checked.warnings)
