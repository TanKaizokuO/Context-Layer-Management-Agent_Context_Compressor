"""One real text call and one real schema call. Run with `make live-check`; uses the plan."""

import pytest

from ctxlayer.providers.base import DEFAULT_MODEL, ModelRequest
from ctxlayer.providers.budget import CallBudget
from ctxlayer.providers.claude_code import ClaudeCodeProvider

pytestmark = pytest.mark.live

SYSTEM = "You are a connectivity check. Do exactly what the user asks."


def test_text_and_schema_calls() -> None:
    provider = CallBudget(ClaudeCodeProvider(), 4)  # 2 calls, each with at most one retry
    text = provider.complete(ModelRequest(SYSTEM, "Reply with the single word: ok", DEFAULT_MODEL))
    assert "ok" in text.text.lower()
    assert text.usage.input_tokens > 0 and text.usage.output_tokens > 0

    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    request = ModelRequest(SYSTEM, "Set the field ok to true.", DEFAULT_MODEL, schema=schema)
    assert provider.complete(request).data == {"ok": True}
