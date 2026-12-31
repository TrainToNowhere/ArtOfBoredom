"""How good the agent is: every account against buy and hold and against chance, forecasts against the base rate."""

import random
import sqlite3
import statistics
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import accumulate, groupby

from gambler.book import latest_prices, parse
from gambler.experiments import ideas
from gambler.markets import SLIPPAGE, fees
from gambler.positions import CAPITAL, account

RANDOM_TRADERS = 1000
RANDOM_MIN_VOLUME = 1_000_000  # USD a day; random traders do not draw thinner markets
SEED = 20261231
MIN_FORECASTS, MIN_DAYS = 20, 14
BINS = (0.0, 0.2, 0.4, 0.6, 0.8)  # lower ends of the groups of the calibration
# Shares of rules and patterns without any effect that look good nevertheless, found by simulation. The standing of a
# rule is calculated again after every case, so more cases mean more chances: 3 % to 8 % within 50 to 300 cases.
CONFIRMED_BY_CHANCE = (0.03, 0.08)
PROMISING_BY_CHANCE = 0.02


@dataclass(frozen=True)
class Score:
    """Brier scores: the mean squared error of the probabilities, 0 is perfect, lower is better."""

    forecasts: int
    agent: float
    base_rate: float


@dataclass(frozen=True)
class Bin:
    """Forecasts with a similar probability: what was said, and how much of it came true."""

    forecasts: int
    said: float
    came_true: float


@dataclass(frozen=True)
class Bet:
    """What a random trader copies from a position: when, how much and how long, but not the coin and the direction."""

    opened: int  # the run whose prices are nearest before
    closed: int
    usd: float
    leverage: int


Forecast = tuple[str, float, float, bool]  # due time, probability, base rate, came true


def score(forecasts: Sequence[Forecast]) -> Score:
    if not forecasts:
        return Score(0, 0.0, 0.0)
    count = len(forecasts)
    agent = sum((p - came_true) ** 2 for _, p, _, came_true in forecasts) / count
    base = sum((rate - came_true) ** 2 for _, _, rate, came_true in forecasts) / count
    return Score(count, agent, base)


def calibration(forecasts: Sequence[Forecast]) -> list[Bin]:
    """Only groups that hold a forecast."""
    groups: dict[int, list[Forecast]] = {}
    for item in forecasts:
        groups.setdefault(bisect_right(BINS, item[1]) - 1, []).append(item)
    return [
        Bin(len(group), statistics.mean(p for _, p, _, _ in group), statistics.mean(true for *_, true in group))
        for _, group in sorted(groups.items())
    ]


def settled_forecasts(conn: sqlite3.Connection, *, by_rule: bool = False) -> list[Forecast]:
    """Of the agent, or those that the script made to test watched rules. Void ones are left out."""
    rows = conn.execute(
        "select f.due_at, f.probability, f.base_rate, s.came_true from forecast f "
        "join settlement s on s.forecast_id = f.id where s.came_true is not null and f.by_rule = ? order by f.due_at",
        (by_rule,),
    )
    return [(due_at, p, rate, bool(came_true)) for due_at, p, rate, came_true in rows]


def max_drawdown(values: Sequence[float]) -> float:
    """The largest loss from an earlier peak, as a share of it; more than 1 if more than everything was lost."""
    peak, worst = 0.0, 0.0
    for value in values:
        peak = max(peak, value)
        worst = max(worst, 1 - value / peak)
    return worst


def daily_fluctuation(values: Sequence[tuple[datetime, float]]) -> float:
    """Standard deviation of the daily changes, as a share of the starting capital; 0 with fewer than three days."""
    last = [list(group)[-1][1] for _, group in groupby(values, key=lambda item: item[0].date())]
    changes = [(after - before) / CAPITAL for before, after in zip(last, last[1:], strict=False)]
    return statistics.stdev(changes) if len(changes) > 1 else 0.0


def random_traders(
    bets: Sequence[Bet], prices: Mapping[int, Mapping[str, sqlite3.Row]], *, seed: int, count: int = RANDOM_TRADERS
) -> list[float]:
    """The profits of traders who bet when the agent does, as much and as long, but on any coin and any direction.

    Coins are drawn by their trading volume. The traders pay the same costs and cannot lose more than a bet.
    """
    rng = random.Random(seed)  # noqa: S311 - a simulation
    draws = {run: _by_volume(prices[run]) for run in {bet.opened for bet in bets}}
    costs = fees(0)[1] + SLIPPAGE
    results = []
    for _ in range(count):
        profit = 0.0
        for bet in bets:
            markets, weights = draws[bet.opened]
            market = markets[bisect_right(weights, rng.random() * weights[-1])]
            before = prices[bet.opened][market]
            after = prices[bet.closed].get(market, before)
            move = after["bid"] / before["ask"] - 1 if rng.random() < 0.5 else 1 - after["ask"] / before["bid"]
            profit += max(bet.usd * bet.leverage * (move - 2 * costs), -bet.usd)
        results.append(profit)
    return results


def report(conn: sqlite3.Connection, standings: Mapping[str, str | None]) -> str:
    """``standings``: what the memory says about the lessons that were tested; empty if it does not answer."""
    times = conn.execute(
        "select min(r.started_at), max(r.started_at) from value v join run r on r.id = v.run_id"
    ).fetchone()
    if times[0] is None:
        return "no run yet"
    first, last = parse(times[0]), parse(times[1])
    days = (last - first) / timedelta(days=1)
    settled = settled_forecasts(conn)
    lines = [f"from {first:%Y-%m-%d %H:%M} to {last:%Y-%m-%d %H:%M} UTC ({days:.1f} days)"]
    if len(settled) < MIN_FORECASTS or days < MIN_DAYS:
        lines.append(
            f"This proves nothing yet: it needs at least {MIN_FORECASTS} settled forecasts and {MIN_DAYS} days, "
            f"and there are {len(settled)} and {days:.1f}."
        )
    lines += ["", *_account_lines(conn, last), "", *_forecast_lines(conn, settled)]
    lines += ["", *_idea_lines(conn), "", *_rule_lines(conn, standings)]
    return "\n".join(lines)


def _account_lines(conn: sqlite3.Connection, now: datetime) -> list[str]:
    head = (
        "mode",
        "value USD",
        "change",
        "buy+hold",
        "max loss",
        "per day",
        "exposure",
        "closed",
        "won",
        "beats chance",
    )
    widths = (13, 11, 9, 10, 10, 9, 10, 8, 6, 14)
    lines = [
        "".join(
            f"{text:<{w}}" if i == 0 else f"{text:>{w}}" for i, (text, w) in enumerate(zip(head, widths, strict=True))
        )
    ]
    refilled = []
    for mode, refills in conn.execute("select mode, refills from account order by started_at, mode").fetchall():
        values = [
            (parse(started_at), total, hold)
            for started_at, total, hold in conn.execute(
                "select r.started_at, v.total, v.hold from value v join run r on r.id = v.run_id where v.mode = ? "
                "order by r.id",
                (mode,),
            )
        ]
        exposure = conn.execute("select avg(exposure) from value where mode = ?", (mode,)).fetchone()[0]
        closed, won = conn.execute(
            "select count(*), coalesce(avg(pnl > 0), 0) from position where mode = ? and status = 'closed'", (mode,)
        ).fetchone()
        cells = [
            f"{values[-1][1]:,.2f}",
            f"{values[-1][1] / CAPITAL - 1:+.2%}",
            f"{values[-1][2] / CAPITAL - 1:+.2%}",
            f"{max_drawdown([CAPITAL, *(total for _, total, _ in values)]):.1%}",
            f"{daily_fluctuation([(at, total) for at, total, _ in values]):.2%}",
            f"{exposure:.0%}",
            str(closed),
            f"{won:.0%}" if closed else "-",
            _against_chance(conn, mode, now),
        ]
        lines.append(f"{mode:<13}" + "".join(f"{cell:>{w}}" for cell, w in zip(cells, widths[1:], strict=True)))
        refilled += [f"{mode} lost nearly everything {refills} times and got new money; the value is without it"] * (
            refills > 0
        )
    lines += [
        *refilled,
        "buy+hold: half BTC, half ETH since the first run of the mode. max loss: from an earlier peak. exposure: size "
        "of all positions with leverage, mean.",
        f"beats chance: share of {RANDOM_TRADERS:,} random traders with the same times, amounts and leverage that did "
        "worse.",
    ]
    return lines


def _against_chance(conn: sqlite3.Connection, mode: str, now: datetime) -> str:
    runs = conn.execute(
        "select id, started_at from run where id in (select run_id from price) order by started_at"
    ).fetchall()
    starts = [row["started_at"] for row in runs]

    def nearest(at: str | None) -> int:
        """The last run with prices before that time."""
        index = len(runs) if at is None else max(bisect_right(starts, at), 1)
        return int(runs[index - 1]["id"])

    bets = [
        Bet(nearest(row["opened_at"]), nearest(row["closed_at"]), row["usd"], row["leverage"])
        for row in conn.execute(
            "select * from position where mode = ? and status in ('open', 'closed') order by id", (mode,)
        )
    ]
    if not bets:
        return "-"
    prices: dict[int, dict[str, sqlite3.Row]] = {}
    for run in {run for bet in bets for run in (bet.opened, bet.closed)}:
        rows = conn.execute(
            "select * from price where run_id = ? and volume_usd >= ? and bid > 0", (run, RANDOM_MIN_VOLUME)
        )
        prices[run] = {row["market"]: row for row in rows}
    profit = account(conn, mode, latest_prices(conn), now).net - CAPITAL
    results = random_traders(bets, prices, seed=SEED)
    return f"{sum(profit > other for other in results) / len(results):.0%}"


def _forecast_lines(conn: sqlite3.Connection, settled: Sequence[Forecast]) -> list[str]:
    void = conn.execute("select count(*) from settlement where came_true is null").fetchone()[0]
    lines = [f"Forecasts of the agent: {len(settled)} settled, {void} void (Brier score, lower is better)"]
    if settled:
        lines.append(f"{'week due':<12}{'forecasts':>10}{'agent':>9}{'base rate':>12}{'agent better by':>18}")
        for week, group in groupby(settled, key=lambda row: parse(row[0]).strftime("%G-W%V")):
            lines.append(_score_line(week, score(list(group))))
        lines.append(_score_line("total", score(settled)))
        lines += [
            f"said {item.said:.0%}, came true {item.came_true:.0%} ({item.forecasts} forecasts)"
            for item in calibration(settled)
        ]
    return lines


def _score_line(label: str, result: Score) -> str:
    better = result.base_rate - result.agent
    return f"{label:<12}{result.forecasts:>10}{result.agent:>9.3f}{result.base_rate:>12.3f}{better:>+18.3f}"


def _idea_lines(conn: sqlite3.Connection) -> list[str]:
    started, held, failed = conn.execute(
        "select (select count(*) from experiment), (select count(*) from conclusion where verdict = 'holds'), "
        "(select count(*) from conclusion where verdict = 'fails')"
    ).fetchone()
    lines = [f"Experiments: {started}, of these {held} hold and {failed} failed so far"]
    lines.append(
        f"{'kind of idea':<20}{'experiments':>12}{'forecasts':>11}{'came true':>11}{'base rate':>11}{'profit USD':>12}"
    )
    for item in ideas(conn):
        if item.experiments:
            shares = (f"{item.came_true:.0%}", f"{item.base_rate:.0%}") if item.forecasts else ("-", "-")
            lines.append(
                f"{item.idea:<20}{item.experiments:>12}{item.forecasts:>11}{shares[0]:>11}{shares[1]:>11}"
                f"{item.pnl:>12,.2f}"
            )
    return lines


def lessons_tested(conn: sqlite3.Connection) -> list[str]:
    return [row[0] for row in conn.execute("select distinct lesson_id from evidence order by lesson_id")]


def _rule_lines(conn: sqlite3.Connection, standings: Mapping[str, str | None]) -> list[str]:
    checked, promising, watched = conn.execute(
        "select (select count(*) from pattern), (select count(*) from pattern where promising), "
        "(select count(*) from watch where ended is null)"
    ).fetchone()
    tested = len(lessons_tested(conn))
    confirmed = sum(standing == "confirmed" for standing in standings.values())
    refuted = sum(standing == "refuted" for standing in standings.values())
    rules = settled_forecasts(conn, by_rule=True)
    low, high = (share * tested for share in CONFIRMED_BY_CHANCE)
    known = f"{confirmed} confirmed, {refuted} refuted" if standings or not tested else "the memory does not answer"
    return [
        f"Patterns checked against the past: {checked}, promising: {promising} (chance alone: about "
        f"{checked * PROMISING_BY_CHANCE:.1f})",
        f"Rules tested with new forecasts: {tested} ({known}; chance alone would confirm {low:.1f} to {high:.1f})",
        f"Rules watched now: {watched}; their forecasts: {len(rules)} settled, "
        f"{sum(true for *_, true in rules)} came true",
    ]


def _by_volume(prices: Mapping[str, sqlite3.Row]) -> tuple[list[str], list[float]]:
    return list(prices), list(accumulate(row["volume_usd"] for row in prices.values()))
