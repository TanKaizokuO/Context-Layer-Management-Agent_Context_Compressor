"""An offline provider for tests and dry pipelines. Its output is never a result."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from ctxlayer.errors import ProviderError
from ctxlayer.providers.base import ModelRequest, ModelResponse
from ctxlayer.tokens import HeuristicCounter
from ctxlayer.types import Usage

# A canned reply: text, structured data, or a complete response.
Reply = str | Mapping[str, Any] | ModelResponse


class FakeProvider:
    name = "fake"

    def __init__(self, handler: Callable[[ModelRequest], Reply] | Sequence[Reply]) -> None:
        self._handler = handler if callable(handler) else None
        self._queue: list[Reply] = [] if callable(handler) else list(handler)
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        if self._handler is not None:
            reply = self._handler(request)
        elif self._queue:
            reply = self._queue.pop(0)
        else:
            raise ProviderError("fake provider has no response left")
        if isinstance(reply, ModelResponse):
            return replace(reply, provider=self.name)
        if isinstance(reply, str):
            text, data = reply, None
        else:
            data = dict(reply)
            text = json.dumps(data)
        counter = HeuristicCounter()
        usage = Usage(
            calls=1,
            input_tokens=counter.count(request.system) + counter.count(request.prompt),
            output_tokens=counter.count(text),
        )
        return ModelResponse(text, data, usage, request.model, self.name)
