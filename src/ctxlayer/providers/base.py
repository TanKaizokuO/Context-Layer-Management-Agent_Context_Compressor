"""The provider contract shared by the fake, replay and live providers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any, Protocol, runtime_checkable

from ctxlayer.types import Usage

DEFAULT_MODEL = "claude-haiku-5-5"  # answerer and compressor
DEFAULT_JUDGE_MODEL = "claude-sonnet-5-6"


@dataclass(frozen=True)
class ModelRequest:
    system: str
    prompt: str
    model: str
    schema: Mapping[str, Any] | None = None
    tag: str = ""  # a label for logs and cassettes; not part of the replay key


@dataclass(frozen=True)
class ModelResponse:
    text: str
    data: Any  # parsed structured output when the request had a schema, else None
    usage: Usage
    model: str
    provider: str = ""  # who produced the reply: "fake", "claude-code", ...

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ModelResponse:
        return cls(
            text=data["text"],
            data=data["data"],
            usage=Usage.from_dict(data["usage"]),
            model=data["model"],
            provider=data["provider"],
        )


class ModelProvider(Protocol):
    @property
    def name(self) -> str: ...

    def complete(self, request: ModelRequest) -> ModelResponse: ...


@runtime_checkable
class RetryingProvider(Protocol):
    """A provider that retries by itself. It must call `on_retry` before every retry."""

    on_retry: Callable[[], None] | None
