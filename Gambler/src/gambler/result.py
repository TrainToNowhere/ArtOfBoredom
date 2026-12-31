"""How good the agent is: forecasts against the base rate, portfolio against buy and hold and against chance."""

import random
import sqlite3
import statistics
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import accumulate, groupby

from gambler.book import latest_bids, parse
from gambler.markets import FEE, SLIPPAGE
from gambler.trading import AGENT, CAPITAL, HOLD

RANDOM_TRADERS = 1000
SEED = 20261231
MIN_FORECASTS, MIN_DAYS = 20, 14


@dataclass(frozen=True)
class Score:
    """Brier scores: the mean squared error of the probabilities, 0 is perfect, lower is better."""

    forecasts: int
    agent: float
    base_rate: float


@dataclass(frozen=True)
class Risk:
    drawdown: float  # largest loss from an earlier peak, as a share of it
    per_day: float  # standard deviation of the daily changes
    largest_position: float  # mean share of the largest position
    other_coins: float  # mean share of the coins other than BTC and ETH


@dataclass(frozen=True)
class Order:
    run_id: int
    usd: float


def score(forecasts: Sequence[tuple[float, float, bool]]) -> Score:
    """``forecasts``: the agent's probability, the base rate, and whether it came true."""
    if not forecasts:
        return Score(0, 0.0, 0.0)
    count = len(forecasts)
    agent = sum((p - came_true) ** 2 for p, _, came_true in forecasts) / count
    base = sum((rate - came_true) ** 2 for _, rate, came_true in forecasts) / count
    return Score(count, agent, base)


def settled_forecasts(conn: sqlite3.Connection) -> list[tuple[float, float, bool]]:
    return [(p, rate, came_true) for _, p, rate, came_true in _settled(conn)]


def max_drawdown(values: Sequence[float]) -> float:
    peak, worst = 0.0, 0.0
    for value in values:
        peak = max(peak, value)
        worst = max(worst, 1 - value / peak)
    return worst


def daily_fluctuation(values: Sequence[tuple[datetime, float]]) -> float:
    """Of the last value of each day; 0 with fewer than three days."""
    last = [list(group)[-1][1] for _, group in groupby(values, key=lambda item: item[0].date())]
    changes = [after / before - 1 for before, after in zip(last, last[1:], strict=False)]
    return statistics.stdev(changes) if len(changes) > 1 else 0.0


def random_traders(
    orders: Sequence[Order],
    prices: Mapping[int, Mapping[str, sqlite3.Row]],
    bids: Mapping[str, float],
    *,
    seed: int,
    count: int = RANDOM_TRADERS,
) -> list[float]:
    """The final values of traders who order when the agent does, for the same amounts, but any coin and any side.

    ``prices``: of the runs with orders; ``bids``: what the coins are worth at the end. Coins are drawn by their trading
    volume. The traders pay the same costs and cannot spend more than they have.
    """
    rng = random.Random(seed)  # noqa: S311 - a simulation
    draws = {run_id: _by_volume(prices[run_id]) for run_id in {order.run_id for order in orders}}
    results = []
    for _ in range(count):
        cash = float(CAPITAL)
        held: dict[str, float] = {}
        for order in orders:
            now = prices[order.run_id]
            sellable = [market for market in held if market in now]
            if sellable and (rng.random() < 0.5 or cash < 1):
                market = rng.choice(sellable)
                price = now[market]["bid"] * (1 - float(SLIPPAGE))
                volume = min(held[market], order.usd / price)
                cash += volume * price * (1 - float(FEE))
                held[market] -= volume
                if held[market] <= 0:
                    del held[market]
            else:
                markets, weights = draws[order.run_id]
                market = markets[bisect_right(weights, rng.random() * weights[-1])]
                spent = min(cash, order.usd)
                cash -= spent
                bought = spent / (now[market]["ask"] * (1 + float(SLIPPAGE)) * (1 + float(FEE)))
                held[market] = held.get(market, 0.0) + bought
        results.append(cash + sum(volume * bids[market] for market, volume in held.items()))
    return results


def report(conn: sqlite3.Connection) -> str:
    values = _values(conn)
    if not values[AGENT]:
        return "no run yet"
    first, last = values[AGENT][0][0], values[AGENT][-1][0]
    days = (last - first) / timedelta(days=1)
    settled = _settled(conn)
    lines = [f"from {first:%Y-%m-%d %H:%M} to {last:%Y-%m-%d %H:%M} UTC ({days:.1f} days)"]
    if len(settled) < MIN_FORECASTS or days < MIN_DAYS:
        lines.append(
            f"This proves nothing yet: it needs at least {MIN_FORECASTS} settled forecasts and {MIN_DAYS} days, "
            f"and there are {len(settled)} and {days:.1f}."
        )
    lines += ["", f"{'Portfolio':<29}{'agent':>10}{'buy and hold':>15}"]
    final = {name: series[-1][1] for name, series in values.items()}
    change = {name: value / float(CAPITAL) - 1 for name, value in final.items()}
    risk = {name: _risk(conn, name, series) for name, series in values.items()}
    for label, agent, hold, style in (
        ("value in USD", final[AGENT], final[HOLD], ",.2f"),
        ("change", change[AGENT], change[HOLD], "+.2%"),
        ("largest loss from a peak", risk[AGENT].drawdown, risk[HOLD].drawdown, ".2%"),
        ("fluctuation per day", risk[AGENT].per_day, risk[HOLD].per_day, ".2%"),
        ("largest position (mean)", risk[AGENT].largest_position, risk[HOLD].largest_position, ".0%"),
        ("coins besides BTC, ETH (mean)", risk[AGENT].other_coins, risk[HOLD].other_coins, ".0%"),
    ):
        lines.append(f"{label:<29}{format(agent, style):>10}{format(hold, style):>15}")
    lines += ["", _against_chance(conn, final[AGENT]), "", *_forecast_lines(conn, settled)]
    return "\n".join(lines)


def _against_chance(conn: sqlite3.Connection, value: float) -> str:
    # The portfolio is valued at the start of a run, so the orders of the last run are not in its value yet.
    valued = "status = 'filled' and run_id < (select max(run_id) from value)"
    rows = conn.execute(f"select run_id, usd from trade where {valued} order by id")  # noqa: S608 - fixed words
    orders = [Order(run_id, float(usd)) for run_id, usd in rows]
    if not orders:
        return "Chance: no trade whose result is known yet"
    prices: dict[int, dict[str, sqlite3.Row]] = {}
    for row in conn.execute(f"select * from price where run_id in (select run_id from trade where {valued})"):  # noqa: S608 - fixed words
        prices.setdefault(row["run_id"], {})[row["market"]] = row
    results = random_traders(orders, prices, latest_bids(conn), seed=SEED)
    beaten = sum(value > other for other in results) / len(results)
    return (
        f"Chance: the agent beats {beaten:.0%} of {len(results):,} random traders with the same order times and "
        f"amounts ({len(orders)} orders; the traders' median: {statistics.median(results):,.2f} USD)"
    )


def _forecast_lines(conn: sqlite3.Connection, settled: Sequence[tuple[str, float, float, bool]]) -> list[str]:
    void = conn.execute("select count(*) from settlement where came_true is null").fetchone()[0]
    lines = [f"Forecasts: {len(settled)} settled, {void} void (Brier score, lower is better)"]
    if settled:
        lines.append(f"{'week due':<12}{'forecasts':>10}{'agent':>9}{'base rate':>12}{'agent better by':>18}")
        for week, group in groupby(settled, key=lambda row: parse(row[0]).strftime("%G-W%V")):
            lines.append(_score_line(week, score([row[1:] for row in group])))
        lines.append(_score_line("total", score([row[1:] for row in settled])))
    return lines


def _score_line(label: str, result: Score) -> str:
    better = result.base_rate - result.agent
    return f"{label:<12}{result.forecasts:>10}{result.agent:>9.3f}{result.base_rate:>12.3f}{better:>+18.3f}"


def _settled(conn: sqlite3.Connection) -> list[tuple[str, float, float, bool]]:
    """Due time, probability, base rate and result of all forecasts that are not void."""
    rows = conn.execute(
        "select f.due_at, f.probability, f.base_rate, s.came_true from forecast f "
        "join settlement s on s.forecast_id = f.id where s.came_true is not null order by f.due_at"
    )
    return [(due_at, p, rate, bool(came_true)) for due_at, p, rate, came_true in rows]


def _values(conn: sqlite3.Connection) -> dict[str, list[tuple[datetime, float]]]:
    values: dict[str, list[tuple[datetime, float]]] = {AGENT: [], HOLD: []}
    for portfolio, started_at, total in conn.execute(
        "select v.portfolio, r.started_at, v.total from value v join run r on r.id = v.run_id order by r.id"
    ):
        values[portfolio].append((parse(started_at), total))
    return values


def _risk(conn: sqlite3.Connection, portfolio: str, values: Sequence[tuple[datetime, float]]) -> Risk:
    largest, other = conn.execute(
        "select avg(largest_share), avg(other_share) from value where portfolio = ?", (portfolio,)
    ).fetchone()
    return Risk(max_drawdown([float(CAPITAL), *(v for _, v in values)]), daily_fluctuation(values), largest, other)


def _by_volume(prices: Mapping[str, sqlite3.Row]) -> tuple[list[str], list[float]]:
    return list(prices), list(accumulate(row["volume_usd"] for row in prices.values()))
