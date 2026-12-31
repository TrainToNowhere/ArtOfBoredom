"""How good the agent is: forecasts against the base rate, portfolio against buy and hold."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Score:
    """Brier scores: the mean squared error of the probabilities, 0 is perfect, lower is better."""

    forecasts: int
    agent: float
    base_rate: float


def score(forecasts: Sequence[tuple[float, float, bool]]) -> Score:
    """``forecasts``: the agent's probability, the base rate, and whether it came true."""
    if not forecasts:
        return Score(0, 0.0, 0.0)
    count = len(forecasts)
    agent = sum((p - came_true) ** 2 for p, _, came_true in forecasts) / count
    base = sum((rate - came_true) ** 2 for _, rate, came_true in forecasts) / count
    return Score(count, agent, base)


def settled_forecasts(conn: sqlite3.Connection) -> list[tuple[float, float, bool]]:
    rows = conn.execute(
        "select f.probability, f.base_rate, s.came_true from forecast f join settlement s on s.forecast_id = f.id "
        "where s.came_true is not null order by f.due_at"
    )
    return [(p, rate, bool(came_true)) for p, rate, came_true in rows]
