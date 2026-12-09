"""Thin Claude wrapper (only used with --backend claude)."""
from __future__ import annotations

import os

MODEL = os.environ.get("RSI_MODEL", "claude-opus-5-5")
PRICE_PER_MTOK = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0),
                  "claude-haiku-5-5": (0.10, 0.50)}

_client = None


def ask(system: str, user: str, output_format):
    """Returns (parsed pydantic object or None, cost_usd)."""
    global _client
    import anthropic

    if _client is None:
        _client = anthropic.Anthropic()  # ANTHROPIC_API_KEY or `ant auth login`
    resp = _client.messages.parse(
        model=MODEL,
        max_tokens=16000,
        output_config={"effort": "medium"},
        system=system,
        messages=[{"role": "user", "content": user}],
        output_format=output_format,
    )
    pin, pout = PRICE_PER_MTOK.get(MODEL, (4.0, 20.0))
    cost = (resp.usage.input_tokens * pin + resp.usage.output_tokens * pout) / 1e6
    if resp.stop_reason in ("refusal", "max_tokens"):
        return None, cost
    return resp.parsed_output, cost
