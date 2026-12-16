"""Model prices in US dollars per million tokens (NF-4).

Keep this table current: prices change. Claude prices were taken from Anthropic's
published rates (Nov 2026). OpenAI prices are intentionally left for you to fill
in from https://developers.openai.com/api/docs/pricing when you pick the models
to compare; until then their cost is reported as unknown rather than guessed.
Local Ollama models cost nothing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Price:
    input_per_m: float
    output_per_m: float
    cached_input_per_m: float | None = None


PRICES: dict[tuple[str, str], Price] = {
    ("anthropic", "claude-opus-5-5"): Price(4.00, 20.00, 0.20),
    ("anthropic", "claude-sonnet-5-5"): Price(2.00, 10.00, 0.10),
    ("anthropic", "claude-haiku-5-5"): Price(0.10, 0.50),
    # ("openai", "gpt-5-mini"): Price(..., ...),  # fill in from the OpenAI pricing page
}

_warned: set[tuple[str, str]] = set()


def cost_usd(
    provider: str, model: str, input_tokens: int, output_tokens: int, cached_input_tokens: int = 0
) -> float | None:
    if provider in ("ollama", "fake"):
        return 0.0
    price = PRICES.get((provider, model))
    if price is None:
        if (provider, model) not in _warned:
            _warned.add((provider, model))
            log.warning("no price configured for %s/%s; cost unknown", provider, model)
        return None
    cached_rate = (
        price.cached_input_per_m if price.cached_input_per_m is not None else price.input_per_m
    )
    uncached = max(input_tokens - cached_input_tokens, 0)
    return (
        uncached * price.input_per_m
        + cached_input_tokens * cached_rate
        + output_tokens * price.output_per_m
    ) / 1_000_000
