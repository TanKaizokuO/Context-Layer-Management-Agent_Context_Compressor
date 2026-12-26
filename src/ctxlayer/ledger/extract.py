"""Ask a model for facts, one schema call per chunk. The model proposes; code decides."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from importlib import resources
from typing import Any

from ctxlayer.errors import CtxError, ProviderError
from ctxlayer.ledger.model import KINDS, PRIORITIES, Fact
from ctxlayer.ledger.verify import verify
from ctxlayer.providers.base import DEFAULT_MODEL, ModelProvider, ModelRequest
from ctxlayer.tokens import TokenCounter
from ctxlayer.types import Transcript, Turn, Usage

MAX_CHUNK_TOKENS = 30_000
_NEW_ID = re.compile(r"f\d+")

_STRINGS = {"type": "array", "items": {"type": "string"}}
_PROPERTIES: Mapping[str, Any] = {
    "kind": {"type": "string", "enum": list(KINDS)},
    "text": {"type": "string"},
    "source_turns": _STRINGS,
    "quote": {"type": "string"},
    "priority": {"type": "integer", "enum": list(PRIORITIES)},
    "supersedes": _STRINGS,
}
SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": _PROPERTIES,
                "required": list(_PROPERTIES),
                "additionalProperties": False,
            },
        }
    },
    "required": ["facts"],
    "additionalProperties": False,
}

# Transcript text is untrusted, so it must not be able to close either data block.
_CLOSING_TAG = re.compile(r"<(?=\s*/\s*(?:transcript|known_facts))", re.IGNORECASE)


@dataclass(frozen=True)
class Extraction:
    facts: tuple[Fact, ...]
    """As proposed: unverified, with the supersede links set."""
    usage: Usage
    warnings: tuple[str, ...]
    supersedes: Mapping[str, str] = field(default_factory=dict)
    """Id of a fact given as `known` -> id of the new fact that replaces it."""


def chunks(transcript: Transcript, counter: TokenCounter) -> list[tuple[Turn, ...]]:
    """Runs of whole turns of at most `MAX_CHUNK_TOKENS`; a larger turn is a chunk by itself."""
    result: list[tuple[Turn, ...]] = []
    current: list[Turn] = []
    size = 0
    for turn in transcript.turns:
        cost = counter.count(Transcript(transcript.id, (turn,)).render() + "\n")
        if current and size + cost > MAX_CHUNK_TOKENS:
            result.append(tuple(current))
            current, size = [], 0
        current.append(turn)
        size += cost
    if current:
        result.append(tuple(current))
    return result


def _block(tag: str, body: str) -> str:
    return f"<{tag}>\n{_CLOSING_TAG.sub('&lt;', body)}\n</{tag}>"


def _prompt(transcript_id: str, turns: tuple[Turn, ...], known: Sequence[Fact]) -> str:
    listed = "\n".join(
        json.dumps({"id": fact.id, "kind": fact.kind, "text": fact.text}, ensure_ascii=False)
        for fact in known
    )
    session = _block("transcript", Transcript(transcript_id, turns).render())
    return f"{_block('known_facts', listed)}\n\n{session}" if known else session


def _proposals(data: Any) -> list[Mapping[str, Any]]:
    if not isinstance(data, Mapping) or not isinstance(data.get("facts"), list):
        raise ProviderError("extraction reply has no list of facts")
    for entry in data["facts"]:
        if not (
            isinstance(entry, Mapping)
            and set(_PROPERTIES) <= set(entry)
            and isinstance(entry["text"], str)
            and isinstance(entry["supersedes"], list)
            and all(isinstance(old, str) for old in entry["supersedes"])
        ):
            raise ProviderError(f"extraction reply has a malformed fact: {str(entry)[:200]}")
    return list(data["facts"])


def extract(
    transcript: Transcript,
    provider: ModelProvider,
    counter: TokenCounter,
    *,
    model: str = DEFAULT_MODEL,
    known: Sequence[Fact] = (),
) -> Extraction:
    """Ids are given here, in order. A later chunk sees the active facts and may supersede them.

    `known` are facts taken from earlier sessions. Every chunk sees them too. They are not checked
    against this transcript, and their ids must differ from the `f1`, `f2`, ... given here.
    """
    earlier = {fact.id for fact in known}
    if any(_NEW_ID.fullmatch(fact_id) for fact_id in earlier):
        raise CtxError("a known fact has an id that this extraction assigns itself")
    supersedes: dict[str, str] = {}
    system = (resources.files("ctxlayer") / "prompts" / "ledger_extract.md").read_bytes().decode()
    facts: dict[str, Fact] = {}
    passed: set[str] = set()
    warnings: list[str] = []
    usage = Usage()
    for number, turns in enumerate(chunks(transcript, counter), start=1):
        current = [fact for fact in known if supersedes.get(fact.id) not in passed]
        current += [
            fact
            for fact in verify(tuple(facts.values()), transcript).facts
            if fact.status == "active"
        ]
        response = provider.complete(
            ModelRequest(
                system=system,
                prompt=_prompt(transcript.id, turns, current),
                model=model,
                schema=SCHEMA,
                tag=f"ledger:{transcript.id}:{number}",
            )
        )
        usage += response.usage

        added: list[tuple[Fact, Sequence[str]]] = []
        for entry in _proposals(response.data):
            if not entry["text"].strip():
                warnings.append("ignored a proposed fact with no text")
                continue
            try:
                fact = Fact(
                    id=f"f{len(facts) + 1}",
                    kind=entry["kind"],
                    text=entry["text"],
                    source_turns=entry["source_turns"],
                    quote=entry["quote"],
                    priority=entry["priority"],
                )
            except CtxError as error:
                raise ProviderError(f"extraction reply: {error}") from error
            facts[fact.id] = fact
            added.append((fact, entry["supersedes"]))

        passed.update(fact.id for fact in verify([fact for fact, _ in added], transcript).facts)
        shown = {fact.id for fact in current}
        for fact, older in added:
            for old_id in older:
                if old_id not in shown:
                    warnings.append(f"ignored: {fact.id} supersedes unknown fact {old_id}")
                    continue
                # A replacement that passes the checks outranks one that will be dropped.
                if old_id in earlier:
                    if supersedes.get(old_id) not in passed:
                        supersedes[old_id] = fact.id
                elif facts[old_id].superseded_by not in passed:
                    facts[old_id] = replace(
                        facts[old_id], status="superseded", superseded_by=fact.id
                    )
    return Extraction(tuple(facts.values()), usage, tuple(warnings), supersedes)
