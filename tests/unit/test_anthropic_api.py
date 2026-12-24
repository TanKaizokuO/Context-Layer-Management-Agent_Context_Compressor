"""AnthropicProvider against a mock API, and the contract it shares with the other providers.

Every Anthropic case runs twice: with "sdk", the real SDK over a mock HTTP transport, which is
skipped without the `anthropic` extra; and with "stub", a small stand-in for the SDK module.
"""

import json
import logging
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
import test_claude_code as claude

from ctxlayer import cli
from ctxlayer.errors import CallBudgetExceeded, ProviderError, QuotaError
from ctxlayer.providers.anthropic_api import AnthropicProvider
from ctxlayer.providers.base import ModelProvider, ModelRequest
from ctxlayer.providers.budget import CallBudget
from ctxlayer.providers.claude_code import ClaudeCodeProvider
from ctxlayer.providers.fake import FakeProvider
from ctxlayer.providers.replay import ReplayProvider
from ctxlayer.tokens import HeuristicCounter

stub = claude.stub  # the fixture that puts a stub `claude` on PATH

KEY = "sk-ant-test-0123456789-not-a-real-key"
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
TEXT = ModelRequest("be brief", "say ok", "claude-haiku-5-5")
STRUCTURED = ModelRequest("be brief", "set ok", "claude-haiku-5-5", schema=SCHEMA)
DROP = None  # the connection fails before any reply
ROOT = Path(__file__).resolve().parents[2]

# (status, headers, body)
Step = tuple[int, dict[str, str], dict[str, Any]] | None


def ok(
    text: str = "ok",
    stop_reason: str = "end_turn",
    content: list[dict[str, str]] | None = None,
    **usage: int | None,
) -> Step:
    body = {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": content or [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {
            "input_tokens": 3,
            "cache_creation_input_tokens": 100,
            "cache_read_input_tokens": 20,
            "output_tokens": 4,
            **usage,
        },
    }
    return 200, {}, body


def failure(status: int, message: str = "no luck", headers: dict[str, str] | None = None) -> Step:
    body = {"type": "error", "error": {"type": "api_error", "message": message}}
    return status, headers or {}, body


class Api:
    """The mock Messages API: each request takes the next step; the last one repeats."""

    def __init__(self) -> None:
        self.steps: list[Step] = []
        self.requests: list[tuple[dict[str, str], dict[str, Any]]] = []
        self.http_client: Any = None

    def plan(self, *steps: Step) -> None:
        self.steps = list(steps)

    def handle(self, headers: dict[str, str], body: dict[str, Any]) -> Step:
        self.requests.append((headers, body))
        return self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]

    def provider(self) -> AnthropicProvider:
        return AnthropicProvider(http_client=self.http_client)


def stub_sdk(api: Api) -> ModuleType:
    """The parts of the `anthropic` module that the provider uses."""

    class AnthropicError(Exception):
        pass

    class APIConnectionError(AnthropicError):
        pass

    class APIStatusError(AnthropicError):
        def __init__(self, status: int, headers: dict[str, str], body: dict[str, Any]) -> None:
            super().__init__(f"Error code: {status} - {body}")
            self.response = SimpleNamespace(headers=headers)

    class RateLimitError(APIStatusError):
        pass

    class InternalServerError(APIStatusError):
        pass

    class Anthropic:
        def __init__(self, *, api_key: str, **_: Any) -> None:
            self.api_key = api_key
            self.messages = SimpleNamespace(create=self.create)

        def create(self, **params: Any) -> SimpleNamespace:
            step = api.handle({"x-api-key": self.api_key}, params)
            if step is None:
                raise APIConnectionError("Connection error.")
            status, headers, body = step
            if status == 429:
                raise RateLimitError(status, headers, body)
            if status >= 500:
                raise InternalServerError(status, headers, body)
            if status >= 400:
                raise APIStatusError(status, headers, body)
            return SimpleNamespace(
                stop_reason=body["stop_reason"],
                content=[SimpleNamespace(**block) for block in body["content"]],
                usage=SimpleNamespace(**body["usage"]),
            )

    module = ModuleType("anthropic")
    for item in (
        Anthropic,
        AnthropicError,
        APIConnectionError,
        RateLimitError,
        InternalServerError,
    ):
        setattr(module, item.__name__, item)
    return module


def mock_api(kind: str, monkeypatch: pytest.MonkeyPatch) -> Api:
    monkeypatch.setenv("ANTHROPIC_API_KEY", f"{KEY}\n")  # a pasted key often ends in a newline
    for name in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS"):
        monkeypatch.delenv(name, raising=False)
    api = Api()
    if kind == "stub":
        monkeypatch.setitem(sys.modules, "anthropic", stub_sdk(api))
        return api
    pytest.importorskip("anthropic")
    httpx2 = pytest.importorskip("httpx2")  # the SDK's HTTP library

    def transport(request: Any) -> Any:
        step = api.handle(dict(request.headers), json.loads(request.content))
        if step is None:
            raise httpx2.ConnectError("connection refused", request=request)
        status, headers, body = step
        return httpx2.Response(status, headers=headers, json=body)

    api.http_client = httpx2.Client(transport=httpx2.MockTransport(transport))
    return api


@pytest.fixture(params=["sdk", "stub"])
def api(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Api:
    return mock_api(request.param, monkeypatch)


# The contract every ModelProvider keeps.


@dataclass
class Backend:
    provider: ModelProvider
    plan: Callable[..., None]
    text: Callable[[str], Any]  # the step that answers with this text
    data: Callable[[dict[str, Any]], Any]  # the step that answers with this structured output
    failure: Any
    limit: Any = None


def fake_backend() -> Backend:
    steps: list[Any] = []

    def handler(_: ModelRequest) -> Any:
        if isinstance(steps[0], Exception):
            raise steps[0]
        return steps[0]

    def plan(*new: Any) -> None:
        steps[:] = new

    return Backend(
        FakeProvider(handler), plan, lambda text: text, lambda data: data, ProviderError("boom")
    )


LIVE = ["claude-code", "anthropic-sdk", "anthropic-stub"]


@pytest.fixture(params=["fake", *LIVE])
def backend(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Backend:
    if request.param == "fake":
        return fake_backend()
    if request.param == "claude-code":
        script = request.getfixturevalue("stub")
        return Backend(
            ClaudeCodeProvider(),
            script.plan,
            claude.reply,
            lambda data: claude.reply("", structured_output=data),
            claude.FAILURE,
            claude.reply("You've hit your limit", 1, is_error=True),
        )
    api = mock_api(request.param.removeprefix("anthropic-"), monkeypatch)
    return Backend(
        api.provider(),
        api.plan,
        ok,
        lambda data: ok(json.dumps(data)),
        failure(500),
        failure(429),
    )


def test_contract_text_reply(backend: Backend) -> None:
    backend.plan(backend.text("hello"))
    response = backend.provider.complete(TEXT)
    assert (response.text, response.data, response.model) == ("hello", None, TEXT.model)
    assert response.provider == backend.provider.name
    assert response.usage.calls == 1
    assert response.usage.input_tokens > 0 and response.usage.output_tokens > 0


def test_contract_structured_reply(backend: Backend) -> None:
    backend.plan(backend.data({"ok": True}))
    response = backend.provider.complete(STRUCTURED)
    assert response.data == {"ok": True}
    assert json.loads(response.text) == {"ok": True}


def test_contract_reply_replays_from_its_cassette(backend: Backend, tmp_path: Path) -> None:
    backend.plan(backend.data({"ok": True}))
    directory = tmp_path / "cassettes"
    recorded = ReplayProvider(directory, inner=backend.provider).complete(STRUCTURED)
    assert ReplayProvider(directory).complete(STRUCTURED) == recorded


def test_contract_failure_is_a_provider_error_and_is_not_recorded(
    backend: Backend, tmp_path: Path
) -> None:
    backend.plan(backend.failure)
    directory = tmp_path / "cassettes"
    with pytest.raises(ProviderError) as caught:
        ReplayProvider(directory, inner=backend.provider).complete(TEXT)
    assert not isinstance(caught.value, QuotaError)
    assert not directory.exists()


def test_contract_call_cap(backend: Backend) -> None:
    backend.plan(backend.text("hello"))
    budget = CallBudget(backend.provider, 1)
    budget.complete(TEXT)
    with pytest.raises(CallBudgetExceeded):
        budget.complete(TEXT)


@pytest.mark.parametrize("backend", LIVE, indirect=True)
def test_contract_quota_stops_without_a_retry(backend: Backend) -> None:
    backend.plan(backend.limit)
    budget = CallBudget(backend.provider, 5)
    with pytest.raises(QuotaError):
        budget.complete(TEXT)
    assert budget.calls == 1


@pytest.mark.parametrize("backend", LIVE, indirect=True)
def test_contract_a_retry_is_counted(backend: Backend) -> None:
    backend.plan(backend.failure, backend.text("second"))
    budget = CallBudget(backend.provider, 2)
    response = budget.complete(TEXT)
    assert (response.text, response.usage.calls, budget.calls) == ("second", 2, 2)


# The Anthropic provider alone.


def test_request_holds_the_schema_and_nothing_extra(api: Api) -> None:
    api.plan(ok('{"ok": true}'))
    provider = api.provider()
    provider.complete(STRUCTURED)
    provider.complete(TEXT)
    (headers, structured), (_, text) = api.requests
    assert structured == {
        "model": "claude-haiku-5-5",
        "max_tokens": 16_000,
        "system": "be brief",
        "messages": [{"role": "user", "content": "set ok"}],
        "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}},
    }
    assert "output_config" not in text
    assert {KEY, f"Bearer {KEY}"} & set(headers.values())


def test_only_text_blocks_are_the_reply(api: Api) -> None:
    thinking = {"type": "thinking", "thinking": "hmm", "signature": "sig"}
    api.plan(ok(content=[thinking, {"type": "text", "text": '{"ok": true}'}]))
    response = api.provider().complete(STRUCTURED)
    assert (response.text, response.data) == ('{"ok": true}', {"ok": True})


@pytest.mark.parametrize(
    ("model", "usage", "input_tokens", "cost"),
    [
        ("claude-haiku-5-5", {}, 123, (123 * 0.10 + 4 * 0.50) / 1e6),
        # cached tokens count toward the long-prompt boundary
        ("claude-haiku-5-5", {"input_tokens": 100_000}, 100_120, (100_120 * 0.5 + 10) / 1e6),
        ("claude-sonnet-5-6", {}, 123, (123 * 2 + 4 * 10) / 1e6),
        (
            "claude-unpriced",
            {"cache_creation_input_tokens": None, "cache_read_input_tokens": None},
            3,
            0.0,
        ),
    ],
)
def test_usage_and_cost(
    api: Api, model: str, usage: dict[str, int | None], input_tokens: int, cost: float
) -> None:
    api.plan(ok(**usage))
    used = api.provider().complete(replace(TEXT, model=model)).usage
    assert (used.input_tokens, used.output_tokens) == (input_tokens, 4)
    assert used.cost_usd_est == pytest.approx(cost)


@pytest.mark.parametrize("reason", ["refusal", "max_tokens", "model_context_window_exceeded"])
def test_an_unfinished_reply_is_refused_and_not_recorded(
    api: Api, tmp_path: Path, reason: str
) -> None:
    api.plan(ok('{"ok": true}', stop_reason=reason))
    directory = tmp_path / "cassettes"
    with pytest.raises(ProviderError, match=reason):
        ReplayProvider(directory, inner=api.provider()).complete(STRUCTURED)
    assert len(api.requests) == 1
    assert not directory.exists()


def test_a_schema_reply_that_is_not_json(api: Api) -> None:
    api.plan(ok("yes, it is ok"))
    with pytest.raises(ProviderError, match="not the JSON"):
        api.provider().complete(STRUCTURED)


@pytest.mark.parametrize(
    ("headers", "told"), [({"retry-after": "30"}, "retry after 30 s"), ({}, "no retry-after")]
)
def test_rate_limit_says_when_to_retry(api: Api, headers: dict[str, str], told: str) -> None:
    api.plan(failure(429, "slow down", headers))
    with pytest.raises(QuotaError, match=told) as caught:
        api.provider().complete(TEXT)
    assert "slow down" in str(caught.value)
    assert len(api.requests) == 1


@pytest.mark.parametrize("step", [failure(500), failure(529), DROP])
def test_a_server_error_or_dropped_call_is_tried_twice(api: Api, step: Step) -> None:
    api.plan(step)
    with pytest.raises(ProviderError, match="API call failed"):
        api.provider().complete(TEXT)
    assert len(api.requests) == 2


def test_the_cap_blocks_the_retry(api: Api) -> None:
    api.plan(failure(500))
    with pytest.raises(CallBudgetExceeded):
        CallBudget(api.provider(), 1).complete(TEXT)
    assert len(api.requests) == 1


@pytest.mark.parametrize("status", [400, 401, 404])
def test_a_client_error_is_not_retried(api: Api, status: int) -> None:
    api.plan(failure(status, "bad request here"))
    with pytest.raises(ProviderError, match="bad request here"):
        api.provider().complete(TEXT)
    assert len(api.requests) == 1


def test_the_key_reaches_no_log_exception_or_cassette(
    api: Api, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    # A server that echoes the key, in a reply and in every kind of error.
    api.plan(
        ok(f"you sent {KEY}"),
        failure(401, f"bad key {KEY}"),
        failure(400, "x" * 400 + KEY),  # the key straddles the length cut
        failure(429, f"{KEY} is limited", {"retry-after": KEY}),
        failure(500, KEY),
        failure(500, KEY),
        DROP,
    )
    live = ReplayProvider(tmp_path, inner=api.provider())
    assert live.complete(TEXT).text == "you sent [redacted]"
    for number in range(5):
        with pytest.raises(ProviderError) as caught:
            live.complete(replace(TEXT, prompt=f"again {number}"))
        assert KEY[:10] not in "".join(traceback.format_exception(caught.value))
    assert len(api.requests) == 8
    # At DEBUG the SDK itself logs response headers, and this server puts the key in one.
    logged = [r.getMessage() for r in caplog.records if r.name != "anthropic._base_client"]
    assert KEY not in "\n".join(logged)
    (cassette,) = tmp_path.iterdir()
    assert KEY not in cassette.read_text()


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (None, "ANTHROPIC_API_KEY is not set"),
        (" \n", "ANTHROPIC_API_KEY is not set"),
        ("sk-ant-first\nsk-ant-second", "characters that no API key has"),
        ("sk-ant-\u201cquoted\u201d", "characters that no API key has"),
    ],
)
def test_a_missing_or_broken_key_is_refused(
    api: Api, monkeypatch: pytest.MonkeyPatch, value: str | None, message: str
) -> None:
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "another-credential")  # not a substitute
    if value is None:
        monkeypatch.delenv("ANTHROPIC_API_KEY")
    else:
        monkeypatch.setenv("ANTHROPIC_API_KEY", value)
    with pytest.raises(ProviderError, match=message) as caught:
        api.provider()
    assert "sk-ant-" not in str(caught.value)


def test_without_the_sdk_the_error_names_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "anthropic", None)  # makes `import anthropic` fail
    with pytest.raises(ProviderError, match="'anthropic' extra"):
        AnthropicProvider()


def test_bench_run_without_the_sdk_stops_before_writing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setitem(sys.modules, "anthropic", None)
    monkeypatch.setattr(cli, "_benchmark_counter", HeuristicCounter)  # no tiktoken needed
    arguments = ["bench", "run", "--split", "dev", "--compressors", "truncate_recent"]
    arguments += ["--provider", "anthropic", "--max-calls", "100"]
    arguments += ["--bench-dir", str(ROOT / "bench"), "--results-dir", str(tmp_path)]
    assert cli.main(arguments) == 2
    assert "'anthropic' extra" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []
