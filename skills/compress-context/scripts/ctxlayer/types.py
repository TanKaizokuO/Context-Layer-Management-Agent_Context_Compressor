"""Core data types. All are frozen dataclasses with `to_dict` and `from_dict`."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ctxlayer.errors import BudgetError, TranscriptError

ROLES = ("user", "assistant", "tool", "system")


def default_turn_id(position: int) -> str:
    """Id for the turn at 1-based `position` when the source gives none."""
    return f"t{position:04d}"


@dataclass(frozen=True)
class Turn:
    id: str
    role: str
    content: str
    name: str | None = None
    ts: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise TranscriptError("turn id must be a non-empty string")
        if self.role not in ROLES:
            raise TranscriptError(f"turn role must be one of {', '.join(ROLES)}: {self.role!r}")
        if not isinstance(self.content, str):
            raise TranscriptError("turn content must be a string")
        for field, value in (("name", self.name), ("ts", self.ts)):
            if value is not None and not isinstance(value, str):
                raise TranscriptError(f"turn {field} must be a string or null")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, default_id: str | None = None) -> Turn:
        """Build a turn. Unknown keys are ignored. `default_id` fills a missing id."""
        if not isinstance(data, Mapping):
            raise TranscriptError("turn must be a JSON object")
        missing = [key for key in ("role", "content") if key not in data]
        turn_id: Any = data.get("id")
        if turn_id is None:
            turn_id = default_id
        if turn_id is None:
            missing.insert(0, "id")
        if missing:
            raise TranscriptError(f"turn is missing {', '.join(missing)}")
        return cls(
            id=turn_id,
            role=data["role"],
            content=data["content"],
            name=data.get("name"),
            ts=data.get("ts"),
        )


@dataclass(frozen=True)
class Transcript:
    id: str
    turns: tuple[Turn, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "turns", tuple(self.turns))
        seen: set[str] = set()
        for turn in self.turns:
            if turn.id in seen:
                raise TranscriptError(f"duplicate turn id: {turn.id}")
            seen.add(turn.id)

    def render(self) -> str:
        return "\n".join(f"[{turn.id} {turn.role}] {turn.content}" for turn in self.turns)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "turns": [turn.to_dict() for turn in self.turns]}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Transcript:
        return cls(
            id=data["id"],
            turns=tuple(
                Turn.from_dict(turn, default_id=default_turn_id(position))
                for position, turn in enumerate(data["turns"], start=1)
            ),
        )

    @classmethod
    def load(cls, path: str | Path) -> Transcript:
        """Read a `.jsonl` file (one turn per line) or any other file as one `user` turn."""
        source = Path(path)
        try:
            text = source.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as error:
            raise TranscriptError(f"cannot read {source}: {error}") from error
        if source.suffix.lower() == ".jsonl":
            return cls(id=source.stem, turns=_parse_jsonl(text, source))
        if not text.strip():
            return cls(id=source.stem, turns=())
        return cls(id=source.stem, turns=(Turn(default_turn_id(1), "user", text),))


def _parse_jsonl(text: str, source: Path) -> tuple[Turn, ...]:
    turns: list[Turn] = []
    seen: set[str] = set()
    # Split on "\n" only: JSON strings may hold U+2028, which splitlines() would break on.
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.strip():
            continue
        try:
            turn = Turn.from_dict(json.loads(line), default_id=default_turn_id(len(turns) + 1))
        except json.JSONDecodeError as error:
            raise TranscriptError(f"{source} line {number}: bad JSON: {error.msg}") from error
        except TranscriptError as error:
            raise TranscriptError(f"{source} line {number}: {error}") from error
        if turn.id in seen:
            raise TranscriptError(f"{source} line {number}: duplicate turn id: {turn.id}")
        seen.add(turn.id)
        turns.append(turn)
    return tuple(turns)


@dataclass(frozen=True)
class Budget:
    max_tokens: int

    def __post_init__(self) -> None:
        if not isinstance(self.max_tokens, int) or self.max_tokens < 1:
            raise BudgetError(f"budget must be a positive whole number: {self.max_tokens!r}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Budget:
        return cls(max_tokens=data["max_tokens"])


@dataclass(frozen=True)
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_s: float = 0.0
    cost_usd_est: float = 0.0

    def __add__(self, other: Usage) -> Usage:
        if not isinstance(other, Usage):
            return NotImplemented
        return Usage(
            calls=self.calls + other.calls,
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            latency_s=self.latency_s + other.latency_s,
            cost_usd_est=self.cost_usd_est + other.cost_usd_est,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Usage:
        return cls(
            calls=data["calls"],
            input_tokens=data["input_tokens"],
            output_tokens=data["output_tokens"],
            latency_s=data["latency_s"],
            cost_usd_est=data["cost_usd_est"],
        )
