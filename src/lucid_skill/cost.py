"""What a run cost: the agent's own model calls (from its session log) and luseit's (narrator
calls), in tokens, and in dollars at public API prices when the model's price is known.

A subscription does not bill per token, so the dollars are "what this would cost on the API".
A model missing from PRICES gets tokens only, never a guessed price.
"""

from dataclasses import dataclass

# USD per million tokens: input, 5-minute cache write, cache read, output. Anthropic API list
# prices as of 2026-11 (1-hour cache writes are 2x input). shortcut: Haiku 5.5's higher price for
# prompts over 100K tokens is not applied; add tiers if runs that large show up.
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-fable-5-2": (8.0, 10.0, 0.20, 40.0),
    "claude-opus-5-5": (4.0, 5.0, 0.20, 20.0),
    "claude-sonnet-5-5": (2.0, 2.5, 0.10, 10.0),
    "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50),
}


@dataclass
class Usage:
    input: int = 0  # not cached
    cache_write: int = 0
    cache_read: int = 0
    output: int = 0
    usd: float | None = 0.0  # None once any part had no known price

    @property
    def tokens(self) -> int:
        return self.input + self.cache_write + self.cache_read + self.output

    def __add__(self, other: "Usage") -> "Usage":
        usd = None if self.usd is None or other.usd is None else self.usd + other.usd
        return Usage(
            self.input + other.input,
            self.cache_write + other.cache_write,
            self.cache_read + other.cache_read,
            self.output + other.output,
            usd,
        )


def claude(u: dict, model: str | None) -> Usage:
    """A Claude message's `usage` (the API's and Claude Code's log share the shape)."""
    out = Usage(
        input=u.get("input_tokens") or 0,
        cache_write=u.get("cache_creation_input_tokens") or 0,
        cache_read=u.get("cache_read_input_tokens") or 0,
        output=u.get("output_tokens") or 0,
    )
    hour = (u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0
    out.usd = _usd(out, model, hour)
    return out


def codex(u: dict) -> Usage:
    """A Codex `token_count` event's last_token_usage: input_tokens includes the cached part."""
    cached = u.get("cached_input_tokens") or 0
    return Usage(
        input=max((u.get("input_tokens") or 0) - cached, 0),
        cache_write=u.get("cache_write_input_tokens") or 0,
        cache_read=cached,
        output=u.get("output_tokens") or 0,
        usd=None,  # no OpenAI prices kept: tokens only
    )


def _usd(u: Usage, model: str | None, hour_writes: int = 0) -> float | None:
    price = PRICES.get(model or "")
    if price is None:
        return None
    inp, write, read, out = price
    five = u.cache_write - hour_writes
    micro = u.input * inp + five * write + hour_writes * 2 * inp + u.cache_read * read
    return (micro + u.output * out) / 1_000_000


def short(u: Usage) -> str:
    """ "412k tokens ≈ $1.84" (or tokens alone when a price is unknown)."""
    n = u.tokens
    size = f"{n / 1e6:.1f}M" if n >= 1_000_000 else f"{n / 1000:.0f}k" if n >= 1000 else str(n)
    if u.usd is None:
        return f"{size} tokens"
    return f"{size} tokens ≈ " + (f"${u.usd:.2f}" if u.usd >= 0.01 else "<$0.01")
