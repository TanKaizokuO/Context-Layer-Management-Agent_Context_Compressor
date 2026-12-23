import json

import pytest

from ctxlayer.errors import BudgetError, CallBudgetExceeded, ProviderError
from ctxlayer.providers.base import ModelRequest, ModelResponse
from ctxlayer.providers.budget import CallBudget
from ctxlayer.providers.fake import FakeProvider
from ctxlayer.providers.replay import ReplayProvider
from ctxlayer.types import Usage

REQUEST = ModelRequest("system", "prompt", "model-a")


def test_response_round_trip() -> None:
    response = ModelResponse("t", {"a": [1]}, Usage(1, 2, 3, 0.5, 0.1), "m", "fake")
    assert ModelResponse.from_dict(json.loads(json.dumps(response.to_dict()))) == response


def test_fake_provider_with_canned_list() -> None:
    fake = FakeProvider(["hello", {"ok": True}])
    first = fake.complete(REQUEST)
    second = fake.complete(ModelRequest("s", "p", "m", schema={"type": "object"}))
    assert (first.text, first.data, first.provider, first.model) == (
        "hello",
        None,
        "fake",
        "model-a",
    )
    assert second.data == {"ok": True}
    assert json.loads(second.text) == {"ok": True}
    assert first.usage.calls == 1 and first.usage.input_tokens > 0
    assert fake.requests[0] == REQUEST and len(fake.requests) == 2
    with pytest.raises(ProviderError, match="no response left"):
        fake.complete(REQUEST)


def test_fake_provider_with_function_and_full_response() -> None:
    canned = ModelResponse("x", None, Usage(calls=1), "other", "claude-code")
    fake = FakeProvider(lambda request: canned if request.tag == "full" else request.prompt)
    assert fake.complete(REQUEST).text == "prompt"
    full = fake.complete(ModelRequest("s", "p", "m", tag="full"))
    assert (full.text, full.provider) == ("x", "fake")


def test_call_budget_raises_before_the_extra_call() -> None:
    fake = FakeProvider(lambda _: "ok")
    budget = CallBudget(fake, 2)
    budget.complete(REQUEST)
    budget.complete(REQUEST)
    with pytest.raises(CallBudgetExceeded, match="2 model calls"):
        budget.complete(REQUEST)
    assert (budget.calls, len(fake.requests), budget.name) == (2, 2, "fake")


def test_zero_budget_makes_no_call() -> None:
    fake = FakeProvider(["ok"])
    with pytest.raises(CallBudgetExceeded):
        CallBudget(fake, 0).complete(REQUEST)
    assert fake.requests == []


def test_failed_calls_count() -> None:
    budget = CallBudget(FakeProvider([]), 1)
    with pytest.raises(ProviderError):
        budget.complete(REQUEST)
    with pytest.raises(CallBudgetExceeded):
        budget.complete(REQUEST)


def test_call_budget_rejects_bad_setups(tmp_path: pytest.TempPathFactory) -> None:
    with pytest.raises(BudgetError, match="negative"):
        CallBudget(FakeProvider([]), -1)
    with pytest.raises(BudgetError, match="inside ReplayProvider"):
        CallBudget(ReplayProvider(str(tmp_path)), 1)
