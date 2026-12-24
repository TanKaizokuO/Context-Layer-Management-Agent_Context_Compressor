"""Costs computed by hand from the list prices."""

import pytest

from ctxlayer.eval.pricing import break_even_turns, cost_usd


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


def test_several_requests_pay_the_price_of_their_mean_prompt() -> None:
    # 150,000 tokens in two requests are two short prompts: 150,000 x $0.10 + 1,000 x $0.50
    assert cost_usd("claude-haiku-5-5", 150_000, 1_000, 2) == pytest.approx(0.0155)
    # 200,002 in two are two long ones
    assert cost_usd("claude-haiku-5-5", 200_002, 0, 2) == pytest.approx(0.100001)


@pytest.mark.parametrize(
    ("cost", "saved", "turns"),
    [
        (0.003, 0.0016, 1.875),
        (0.0, 0.0016, 0.0),  # free compression has paid for itself at once
        (0.0, 0.0, None),  # nothing saved: it never pays
        (0.003, -0.001, None),
        (None, 0.0016, None),
        (0.0, None, None),
    ],
)
def test_break_even_turns(cost: float | None, saved: float | None, turns: float | None) -> None:
    assert break_even_turns(cost, saved) == (None if turns is None else pytest.approx(turns))
