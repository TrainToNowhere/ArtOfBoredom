"""Small statistics helpers for evaluation (no dependencies)."""

from __future__ import annotations

import math


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion (default 95 %).

    Honest at small n: 5/5 gives [0.57, 1.0], not "1.0". Returns (0.0, 1.0) for n == 0.
    """
    if n <= 0:
        return 0.0, 1.0
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return round(max(0.0, centre - half), 3), round(min(1.0, centre + half), 3)


def rate(successes: int, n: int) -> dict[str, float | int | list[float]]:
    """Proportion with its Wilson 95 % interval, ready for JSON reports."""
    lo, hi = wilson(successes, n)
    return {"k": successes, "n": n, "rate": round(successes / n, 3) if n else 0.0,
            "ci95": [lo, hi]}
