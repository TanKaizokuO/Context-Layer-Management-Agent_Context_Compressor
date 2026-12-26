"""`MemoryStore` as the Python SDK's memory tool. Needs the `anthropic` extra.

The SDK ships its own local filesystem tool. What this one adds is the store's path rules, limits
and scrubbing; the verified ledgers and their merging are in `sessions.py`.
"""

from __future__ import annotations

from typing import Any

from ctxlayer.errors import CtxError
from ctxlayer.memory.store import MemoryStore


def memory_tool(store: MemoryStore) -> Any:
    """A `BetaAbstractMemoryTool` over `store`, for the `tools` of the SDK's tool runner."""
    try:
        from anthropic.lib.tools import BetaAbstractMemoryTool, ToolError
    except ImportError as error:
        raise CtxError("the anthropic extra is not installed: uv sync --extra anthropic") from error

    def run(tool_input: object) -> str:
        result = store.execute(tool_input)
        if result.is_error:
            raise ToolError(result.content)
        return result.content

    class StoreMemoryTool(BetaAbstractMemoryTool):  # type: ignore[misc, unused-ignore]
        # The runner gives `call` the model's input as it came. The store checks all of it, so it
        # does not go through the SDK's command models, which check nothing.
        def call(self, input: object) -> str:
            return run(input)

        def view(self, command: Any) -> str:
            return run(command.to_dict(mode="python", warnings=False))

        create = str_replace = insert = delete = rename = view

    return StoreMemoryTool()
