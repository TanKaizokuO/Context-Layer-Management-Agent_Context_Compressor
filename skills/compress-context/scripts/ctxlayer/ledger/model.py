"""The fact record and the facts file.

A ledger lists as dropped every extracted fact that is not in its output. It cannot list a fact
that was never extracted.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from ctxlayer.errors import CtxError

KINDS = ("constraint", "decision", "state", "value", "preference", "open_item", "other")
STATUSES = ("active", "superseded")
PRIORITIES = (1, 2, 3)  # the lowest is the most important

_REQUIRED = ("id", "kind", "text", "source_turns", "quote")


@dataclass(frozen=True)
class Fact:
    id: str
    kind: str
    text: str
    source_turns: tuple[str, ...]
    quote: str
    status: str = "active"
    superseded_by: str | None = None
    priority: int = 2

    def __post_init__(self) -> None:
        for name, value in (("id", self.id), ("text", self.text)):
            if not isinstance(value, str) or not value.strip():
                raise CtxError(f"fact {name} must be a non-empty string")
        if self.kind not in KINDS:
            raise CtxError(f"fact kind must be one of {', '.join(KINDS)}: {self.kind!r}")
        if not isinstance(self.source_turns, list | tuple) or not all(
            isinstance(turn, str) for turn in self.source_turns
        ):
            raise CtxError("fact source_turns must be a list of turn ids")
        object.__setattr__(self, "source_turns", tuple(self.source_turns))
        if not isinstance(self.quote, str):
            raise CtxError("fact quote must be a string")
        if self.status not in STATUSES:
            raise CtxError(f"fact status must be one of {', '.join(STATUSES)}: {self.status!r}")
        if self.superseded_by is not None and not isinstance(self.superseded_by, str):
            raise CtxError("fact superseded_by must be a string or null")
        if type(self.priority) is not int or self.priority not in PRIORITIES:
            raise CtxError(f"fact priority must be one of {PRIORITIES}: {self.priority!r}")

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "source_turns": list(self.source_turns)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Fact:
        """Unknown keys are refused: a misspelt supersede link would print a stale value."""
        if not isinstance(data, Mapping):
            raise CtxError("fact must be a JSON object")
        unknown = sorted(set(data) - {field.name for field in fields(cls)})
        if unknown:
            raise CtxError(f"fact has unknown keys: {', '.join(unknown)}")
        missing = [name for name in _REQUIRED if name not in data]
        if missing:
            raise CtxError(f"fact is missing {', '.join(missing)}")
        return cls(**data)


@dataclass(frozen=True)
class DroppedFact:
    id: str
    reason: str
    text: str


def read_facts(path: str | Path) -> tuple[tuple[Fact, ...], dict[str, Any]]:
    """Read a `{"facts": [...]}` file: the facts, and any other top-level entries."""
    source = Path(path)
    try:
        data = json.loads(source.read_bytes())
    except (OSError, ValueError, RecursionError) as error:
        raise CtxError(f"cannot read {source}: {error}") from error
    if not isinstance(data, Mapping) or not isinstance(data.get("facts"), list):
        raise CtxError(f'{source}: expected an object with a "facts" list')
    facts = []
    for position, entry in enumerate(data["facts"], start=1):
        try:
            facts.append(Fact.from_dict(entry))
        except CtxError as error:
            raise CtxError(f"{source} fact {position}: {error}") from error
    return tuple(facts), {key: value for key, value in data.items() if key != "facts"}


def load_facts(path: str | Path) -> tuple[Fact, ...]:
    """The facts of a `{"facts": [...]}` file."""
    return read_facts(path)[0]
