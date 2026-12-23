import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from ctxlayer.errors import CallBudgetExceeded, ProviderError
from ctxlayer.providers.base import ModelRequest
from ctxlayer.providers.budget import CallBudget
from ctxlayer.providers.fake import FakeProvider
from ctxlayer.providers.replay import ReplayProvider, request_key

REQUEST = ModelRequest("sys", "prompt", "model-a", schema={"type": "object"}, tag="t1")


def test_key_is_sha256_of_canonical_json() -> None:
    canonical = '{"model":"model-a","prompt":"prompt","schema":{"type":"object"},"system":"sys"}'
    assert request_key(REQUEST) == hashlib.sha256(canonical.encode()).hexdigest()


@pytest.mark.parametrize(
    "change", [{"model": "b"}, {"system": "b"}, {"prompt": "b"}, {"schema": None}]
)
def test_key_covers_every_input(change: dict[str, object]) -> None:
    assert request_key(replace(REQUEST, **change)) != request_key(REQUEST)  # type: ignore[arg-type]


def test_key_ignores_tag_and_schema_key_order() -> None:
    assert request_key(replace(REQUEST, tag="other")) == request_key(REQUEST)
    one = replace(REQUEST, schema={"a": 1, "b": 2})
    two = replace(REQUEST, schema={"b": 2, "a": 1})
    assert request_key(one) == request_key(two)


def test_miss_without_inner_raises(tmp_path: Path) -> None:
    with pytest.raises(ProviderError, match="no cassette"):
        ReplayProvider(tmp_path).complete(REQUEST)


def test_miss_records_then_hit_replays(tmp_path: Path) -> None:
    fake = FakeProvider([{"n": 1}])
    directory = tmp_path / "cassettes"
    recorded = ReplayProvider(directory, inner=fake).complete(REQUEST)
    replayed = ReplayProvider(directory).complete(REQUEST)
    assert replayed == recorded
    assert replayed.provider == "fake"  # the fake mark survives replay
    assert ReplayProvider(directory, inner=fake).complete(REQUEST) == recorded
    assert len(fake.requests) == 1
    assert [path.name for path in directory.iterdir()] == [f"{request_key(REQUEST)}.json"]
    cassette = json.loads(next(directory.iterdir()).read_text())
    assert set(cassette) == {"model", "tag", "response"}
    assert set(cassette["response"]) == {"text", "data", "usage", "model", "provider"}


def test_failed_call_records_nothing(tmp_path: Path) -> None:
    with pytest.raises(ProviderError):
        ReplayProvider(tmp_path, inner=FakeProvider([])).complete(REQUEST)
    assert list(tmp_path.iterdir()) == []


def test_bad_cassette_raises(tmp_path: Path) -> None:
    (tmp_path / f"{request_key(REQUEST)}.json").write_text("{half")
    with pytest.raises(ProviderError, match="bad cassette"):
        ReplayProvider(tmp_path).complete(REQUEST)


def test_hits_do_not_count_against_the_cap(tmp_path: Path) -> None:
    budget = CallBudget(FakeProvider(lambda request: request.prompt), 1)
    replay = ReplayProvider(tmp_path, inner=budget)
    for _ in range(3):
        replay.complete(REQUEST)
    assert budget.calls == 1
    with pytest.raises(CallBudgetExceeded):
        replay.complete(replace(REQUEST, prompt="new"))
