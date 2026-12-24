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


def cost_usd(model: str, input_tokens: int, output_tokens: int, requests: int = 1) -> float | None:
    """Cost of `requests` requests with these token totals, or None for an unknown model.

    The long-prompt price depends on each request, so several requests are priced at their mean
    prompt size.
    """
    prices = PRICES.get(model)
    if prices is None:
        return None
    price = prices[input_tokens > requests * LONG_PROMPT_TOKENS]
    return (input_tokens * price.input + output_tokens * price.output) / 1_000_000


def break_even_turns(
    compression_usd: float | None, saved_usd_per_turn: float | None
) -> float | None:
    """Later requests that must send the packet instead of the source to repay compression.

    0 when compression cost nothing and saves something. None (shown as "n/a") when a price is
    unknown or nothing is saved. Prompt caching is ignored.
    """
    if compression_usd is None or saved_usd_per_turn is None or saved_usd_per_turn <= 0:
        return None
    return compression_usd / saved_usd_per_turn
