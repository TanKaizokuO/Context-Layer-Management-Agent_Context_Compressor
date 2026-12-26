"""The SDK adapter. All but the first test need the `anthropic` extra and are skipped without it.

The SDK's tool runner is driven through a mock HTTP transport, so no request leaves the machine.
"""

import json
import sys

import pytest

from ctxlayer.errors import CtxError
from ctxlayer.memory.sdk_adapter import memory_tool
from ctxlayer.memory.store import MemoryStore

FILE = "/memories/notes.txt"


@pytest.fixture
def store(tmp_path):
    return MemoryStore(tmp_path / "memories")


@pytest.fixture
def lib(store):
    """The SDK's tool module; the test is skipped without the extra."""
    return pytest.importorskip("anthropic.lib.tools")


@pytest.fixture
def tool(lib, store):
    return memory_tool(store)


def test_without_the_extra_the_error_names_it(store, monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", None)
    monkeypatch.setitem(sys.modules, "anthropic.lib.tools", None)

    with pytest.raises(CtxError, match="anthropic extra"):
        memory_tool(store)


def test_it_is_the_sdk_s_memory_tool(lib, tool):
    assert isinstance(tool, lib.BetaAbstractMemoryTool)
    assert tool.to_dict() == {"type": "memory_20250818", "name": "memory"}


COMMANDS = (
    {"command": "create", "path": FILE, "file_text": "one\ntwo\n"},
    {"command": "view", "path": FILE},
    {"command": "view", "path": FILE, "view_range": [2, 2]},
    {"command": "str_replace", "path": FILE, "old_str": "one", "new_str": "1"},
    {"command": "str_replace", "path": FILE, "old_str": "two", "new_str": "2"},
    {"command": "insert", "path": FILE, "insert_line": 0, "insert_text": "zero\n"},
    {"command": "rename", "old_path": FILE, "new_path": "/memories/b.txt"},
    {"command": "view", "path": "/memories"},
    {"command": "delete", "path": "/memories/b.txt"},
)


@pytest.mark.parametrize("entry", ("call", "execute"))
def test_each_command_maps_to_the_store(lib, tool, tmp_path, entry):
    """`call` is what the runner uses; `execute` is the SDK's way with a command model."""
    from anthropic.types.beta import BetaMemoryTool20250818Command

    twin = MemoryStore(tmp_path / "twin")
    for command in COMMANDS:
        if entry == "call":
            answer = tool.call(command)
        else:
            from pydantic import TypeAdapter

            answer = tool.execute(
                TypeAdapter(BetaMemoryTool20250818Command).validate_python(command)
            )
        expected = twin.execute(command)
        assert not expected.is_error
        assert answer == expected.content, command
    assert list(tool_files(tmp_path / "memories")) == list(tool_files(tmp_path / "twin")) == []


def tool_files(root):
    return (path.name for path in root.rglob("*") if path.is_file())


@pytest.mark.parametrize(
    "bad",
    (
        None,
        "view",
        {},
        {"command": "format_disk"},
        {"command": ["view"]},
        {"command": "view"},
        {"command": "view", "path": "/memories/../x"},
        {"command": "view", "path": 7},
        {"command": "create", "path": FILE, "file_text": None},
        {"command": "insert", "path": FILE, "insert_line": "0", "insert_text": "x"},
    ),
)
def test_a_bad_input_is_a_tool_error_with_the_store_s_text(lib, tool, store, bad):
    with pytest.raises(lib.ToolError) as caught:
        tool.call(bad)

    assert caught.value.content == store.execute(bad).content


def test_writes_are_scrubbed(tool, store):
    tool.call({"command": "create", "path": FILE, "file_text": "password=hunter2"})

    assert store.read(FILE) == "password=[REDACTED]"


def test_the_sdk_tool_runner_uses_the_store(lib, tool, store):
    anthropic = pytest.importorskip("anthropic")
    httpx2 = pytest.importorskip("httpx2")  # the SDK's HTTP library
    calls = [
        {"command": "create", "path": FILE, "file_text": "kept\n"},
        {"command": "view", "path": "/memories/../../etc/passwd"},
    ]
    requests = []

    def reply(content, stop_reason):
        return httpx2.Response(
            200,
            json={
                "id": f"msg_{len(requests)}",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-5-5",
                "content": content,
                "stop_reason": stop_reason,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )

    def transport(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            uses = [
                {"type": "tool_use", "id": f"toolu_{n}", "name": "memory", "input": command}
                for n, command in enumerate(calls)
            ]
            return reply(uses, "tool_use")
        return reply([{"type": "text", "text": "done"}], "end_turn")

    client = anthropic.Anthropic(
        api_key="not-a-key",
        base_url="http://mock.invalid",
        http_client=httpx2.Client(transport=httpx2.MockTransport(transport)),
    )
    client.beta.messages.tool_runner(
        model="claude-haiku-5-5",
        max_tokens=64,
        messages=[{"role": "user", "content": "remember"}],
        tools=[tool],
    ).until_done()

    assert requests[0]["tools"] == [{"type": "memory_20250818", "name": "memory"}]
    created, refused = requests[1]["messages"][-1]["content"]
    assert created["content"] == f"File created successfully at: {FILE}"
    assert not created.get("is_error")
    assert refused["is_error"] and "Invalid memory path" in refused["content"]
    assert store.read(FILE) == "kept\n"
