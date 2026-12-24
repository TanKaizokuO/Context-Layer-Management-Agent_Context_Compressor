"""List prices for cost estimates. An estimate from the price list, not a bill.

Source: `SOURCE_URL`, read on `READ_ON`. Prompt caching, batch and data residency prices are not
modelled.
"""

from __future__ import annotations

from typing import NamedTuple

SOURCE_URL = "https://platform.claude.com/docs/en/about-claude/pricing"
READ_ON = "2026-12-24"
LONG_PROMPT_TOKENS = 100_000  # a request whose prompt is over this pays the long-prompt price


class Price(NamedTuple):
    """US dollars per million tokens."""

    input: float
    output: float


# model: (price for prompts up to LONG_PROMPT_TOKENS, price above it)
PRICES: dict[str, tuple[Price, Price]] = {
    "claude-haiku-5-5": (Price(0.10, 0.50), Price(0.50, 2.50)),
    "claude-sonnet-5-6": (Price(2.00, 10.00), Price(2.00, 10.00)),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float | None:
    """Cost of one request, or None for a model that is not in the table.

    The long-prompt price depends on each request, so do not pass the summed tokens of several.
    """
    prices = PRICES.get(model)
    if prices is None:
        return None
    price = prices[input_tokens > LONG_PROMPT_TOKENS]
    return (input_tokens * price.input + output_tokens * price.output) / 1_000_000
