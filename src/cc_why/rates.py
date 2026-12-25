"""What one token weighs, from Anthropic's public API price list.

Source: https://platform.claude.com/docs/en/about-claude/pricing (read 25 Dec 2026).
"""

from typing import NamedTuple

CACHE_WRITE_5M = 1.25  # times the input price
CACHE_WRITE_1H = 2.0
LONG_PROMPT = 100_000


class Rate(NamedTuple):
    """US dollars per million tokens."""

    input: float
    output: float
    cache_read: float


# The first name found inside the model id wins, so newer and longer names come first.
RATES = {
    "fable-5-2": Rate(8, 40, 0.20),
    "fable-5-1": Rate(10, 50, 0.25),
    "fable-5": Rate(10, 50, 1.00),
    "opus-5-6": Rate(4, 20, 0.20),
    "opus-5-5": Rate(4, 20, 0.20),
    "opus-5": Rate(5, 25, 0.50),
    "opus-4-1": Rate(15, 75, 1.50),
    "opus-4-2": Rate(15, 75, 1.50),  # claude-opus-4-20250514, the first Opus 4
    "opus-4": Rate(5, 25, 0.50),  # Opus 4.5 to 4.8
    "sonnet-5-6": Rate(2, 10, 0.10),
    "sonnet-5-5": Rate(2, 10, 0.10),
    "sonnet-5": Rate(2, 10, 0.20),
    "sonnet-4": Rate(3, 15, 0.30),
    "haiku-5-5": Rate(0.10, 0.50, 0.01),
    "haiku-4-5": Rate(1, 5, 0.10),
}
HAIKU_5_5_LONG = Rate(0.50, 2.50, 0.05)


def rate_for(model: str, prompt_tokens: int) -> Rate | None:
    """The rate of a model, or None when it is not in the price list."""
    if "haiku-5-5" in model and prompt_tokens > LONG_PROMPT:
        return HAIKU_5_5_LONG
    return next((rate for name, rate in RATES.items() if name in model), None)
