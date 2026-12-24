"""Costs computed by hand from the list prices."""

import pytest

from ctxlayer.eval.pricing import cost_usd


@pytest.mark.parametrize(
    ("model", "input_tokens", "output_tokens", "dollars"),
    [
        # 100,000 x $0.10 + 1,000 x $0.50, per million
        ("claude-haiku-5-5", 100_000, 1_000, 0.0105),
        # one token more: the whole request pays $0.50 and $2.50
        ("claude-haiku-5-5", 100_001, 1_000, 0.0525005),
        # Sonnet has one price at every length
        ("claude-sonnet-5-6", 1_000, 100, 0.003),
        ("claude-sonnet-5-6", 200_000, 10_000, 0.5),
        ("claude-haiku-5-5", 0, 0, 0.0),
    ],
)
def test_cost_of_a_request(
    model: str, input_tokens: int, output_tokens: int, dollars: float
) -> None:
    assert cost_usd(model, input_tokens, output_tokens) == pytest.approx(dollars, rel=1e-12)


def test_an_unknown_model_has_no_price() -> None:
    assert cost_usd("claude-unknown-1", 1_000, 100) is None
