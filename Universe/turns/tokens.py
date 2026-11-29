"""Token estimation without a tokenizer, and calibration against the truth.

A tokenizer would be more exact, but it is model-specific, often a heavy
dependency, and still wrong when the server silently re-renders the prompt.
Instead: estimate conservatively, then learn from the `usage` the provider
returns. `Calibration` keeps an exponential moving average of
`actual / estimated`; after a turn or two the estimate is close enough to
manage a window with.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from typing import Any

# Roughly four ASCII characters per token. Every non-ASCII character is counted
# as more than one token, which is conservative for accented Latin text and
# about right for CJK.
ASCII_PER_TOKEN = 4.0
WIDE_TOKEN = 1.2
MESSAGE_OVERHEAD = 4  # role, separators, reply priming
TOOL_CALL_OVERHEAD = 8
IMAGE_TOKENS = 1000


def estimate_text(text: str) -> int:
    """Estimate tokens for a string. Never returns 0 for non-empty text."""
    if not text:
        return 0
    latin = 0
    wide = 0
    for char in text:
        if ord(char) < 128:
            latin += 1
        else:
            wide += 1
    return max(1, math.ceil(latin / ASCII_PER_TOKEN + wide * WIDE_TOKEN))


def estimate_json(value: Any) -> int:
    """Estimate a JSON-serialisable value as it would appear in a prompt."""
    return estimate_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def _content_tokens(content: Any) -> int:
    if content is None:
        return 0
    if isinstance(content, str):
        return estimate_text(content)
    if isinstance(content, list):
        total = 0
        for part in content:
            if not isinstance(part, dict):
                total += estimate_text(str(part))
            elif part.get("type") == "text":
                total += estimate_text(part.get("text", ""))
            elif part.get("type") in ("image_url", "input_image", "image"):
                total += IMAGE_TOKENS
            else:
                total += estimate_text(str(part.get("text") or ""))
        return total
    return estimate_text(str(content))


def estimate_message(message: dict[str, Any]) -> int:
    """Estimate one chat message, including its tool calls."""
    total = MESSAGE_OVERHEAD + _content_tokens(message.get("content"))
    if message.get("name"):
        total += estimate_text(str(message["name"]))
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        total += TOOL_CALL_OVERHEAD
        total += estimate_text(str(function.get("name", "")))
        total += estimate_text(str(function.get("arguments", "")))
    return total


def estimate_messages(messages: Iterable[dict[str, Any]]) -> int:
    return sum(estimate_message(message) for message in messages)


def estimate_tools(tools: Iterable[dict[str, Any]] | None) -> int:
    """Estimate the JSON tool schemas that ride along with every request."""
    if not tools:
        return 0
    return estimate_json(list(tools)) + 8


def clip_text(text: str, max_tokens: int, marker: str = "\n\n[…truncated by runtime…]") -> str:
    """Cut text down to roughly `max_tokens`, keeping the head."""
    if max_tokens <= 0 or estimate_text(text) <= max_tokens:
        return text
    budget_chars = max(1, int(len(text) * max_tokens / max(1, estimate_text(text)) * 0.92))
    while budget_chars > 1 and estimate_text(text[:budget_chars]) > max_tokens:
        budget_chars = int(budget_chars * 0.9)
    return text[:budget_chars].rstrip() + marker


def human_tokens(count: int | None) -> str:
    if count is None:
        return "—"
    count = int(count)
    if count < 0:
        return "—"
    if count < 1000:
        return str(count)
    if count < 100_000:
        value = f"{count / 1000:.1f}".rstrip("0").rstrip(".")
        return value + "k"
    value = f"{count / 1_000_000:.1f}".rstrip("0").rstrip(".")
    return value + "M"


class Calibration:
    """Learn `actual_prompt_tokens / estimated_tokens` from real usage.

    Starts at 1.0 (trust the estimate). Each observation moves the ratio by
    `weight`; the first observation is taken as-is. Clamped so one absurd
    provider reply cannot poison the budget.
    """

    def __init__(self, weight: float = 0.35, low: float = 0.5, high: float = 3.0):
        self.ratio = 1.0
        self.weight = weight
        self.low = low
        self.high = high
        self.samples = 0

    def apply(self, estimate: int) -> int:
        return max(0, int(round(estimate * self.ratio)))

    def observe(self, estimate: int, actual: int | None) -> float | None:
        """Feed one real prompt size. Returns the new ratio, or None if ignored."""
        if not actual or actual < 32 or estimate <= 0:
            return None
        observed = actual / estimate
        if self.samples == 0:
            self.ratio = observed
        else:
            self.ratio = (1 - self.weight) * self.ratio + self.weight * observed
        self.ratio = min(self.high, max(self.low, self.ratio))
        self.samples += 1
        return self.ratio
