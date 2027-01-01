"""How good the agent is: every account against buy and hold and against chance, forecasts against the base rate."""

import random
import sqlite3
import statistics
from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import accumulate, groupby

from silly_questions.retrieval.lessons import MIN_CASES

from gambler.book import latest_prices, parse, stamp
from gambler.experiments import ideas
from gambler.forecasts import COUNTS
from gambler.markets import SLIPPAGE
from gambler.positions import CAPITAL, Position, account, all_opened, equity, load, mark, paid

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
    """What a random trader copies from a position: everything but the coin and the direction."""

    opened: int  # runs, for their prices
    closed: int
    usd: float
    size: float
    costs: float  # fees, margin and slippage in USD, as the position paid them
    spreads: int  # how often half the spread was lost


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

    Coins are drawn by their trading volume at the opening. The traders pay what the agent paid, otherwise its lower
    fees would look like skill, and cannot lose more than a bet.
    """
    rng = random.Random(seed)  # noqa: S311 - a simulation
    draws = {run: _by_volume(prices[run]) for run in {bet.opened for bet in bets}}
    results = []
    for _ in range(count):
        profit = 0.0
        for bet in bets:
            markets, weights = draws[bet.opened]
            market = markets[bisect_right(weights, rng.random() * weights[-1])]
            before = prices[bet.opened][market]
            after = prices[bet.closed].get(market, before)
            move = (after["bid"] + after["ask"]) / (before["bid"] + before["ask"]) - 1
            half_spread = (before["ask"] / before["bid"] - 1) / 2
            gain = move if rng.random() < 0.5 else -move
            profit += max(bet.size * (gain - bet.spreads * half_spread) - bet.costs, -bet.usd)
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
    results: list[tuple[str, ...]] = [("mode", "value USD", "change", "buy+hold", "closed", "won", "beats chance")]
    risks: list[tuple[str, ...]] = [
        ("mode", "max loss", "buy+hold", "per day", "buy+hold", "exposure", "largest coin", "not BTC/ETH")
    ]
    refilled, origins = [], []
    for mode, refills in conn.execute("select mode, refills from account order by started_at, mode").fetchall():
        rows = conn.execute(
            "select r.started_at, v.* from value v join run r on r.id = v.run_id where v.mode = ? order by r.id",
            (mode,),
        ).fetchall()
        closed, won = conn.execute(
            "select count(*), coalesce(avg(pnl > 0), 0) from position where mode = ? and status = 'closed'", (mode,)
        ).fetchone()
        results.append(
            (
                mode,
                f"{rows[-1]['total']:,.2f}",
                f"{rows[-1]['total'] / CAPITAL - 1:+.2%}",
                f"{rows[-1]['hold'] / CAPITAL - 1:+.2%}",
                str(closed),
                f"{won:.0%}" if closed else "-",
                _against_chance(conn, mode, now),
            )
        )
        risks.append(
            (
                mode,
                *(f"{max_drawdown([CAPITAL, *(row[of] for row in rows)]):.1%}" for of in ("total", "hold")),
                *(
                    f"{daily_fluctuation([(parse(row['started_at']), row[of]) for row in rows]):.2%}"
                    for of in ("total", "hold")
                ),
                *(
                    f"{statistics.mean(row[share] for row in rows):.0%}"
                    for share in ("exposure", "largest_share", "other_share")
                ),
            )
        )
        origins.append(_origin_line(conn, mode, now))
        if refills:
            refilled.append(f"{mode} lost nearly everything {refills} times and got new money; the value is without it")
    return [
        "Result",
        *_table(results),
        *refilled,
        *origins,
        "after the last run: with its trades, at the prices of its start. value USD is from before these trades.",
        "open: what the open positions have gained or lost, before the fees of closing them.",
        "buy+hold: half BTC, half ETH since the first run of the mode.",
        f"beats chance: share of {RANDOM_TRADERS:,} random traders with the same times, amounts and costs that did "
        "worse.",
        "",
        "Risk",
        *_table(risks),
        "max loss: from an earlier peak. per day: how much the value fluctuates. exposure: size of all positions with "
        "leverage. The last three are means, as shares of the account.",
    ]


def _origin_line(conn: sqlite3.Connection, mode: str, now: datetime) -> str:
    """What the ended positions brought, and what the open ones are worth before the costs of closing them."""
    prices = latest_prices(conn)
    closed = conn.execute("select coalesce(sum(pnl), 0) from position where mode = ?", (mode,)).fetchone()[0]
    still_open = sum(equity(position, mark(position, prices), now) - position.usd for position in load(conn, mode))
    total = CAPITAL + closed + still_open
    return f"{mode} after the last run: {CAPITAL:,.2f} {closed:+,.2f} closed {still_open:+,.2f} open = {total:,.2f}"


def _table(rows: Sequence[Sequence[str]]) -> list[str]:
    return [f"{row[0]:<13}" + "".join(f"{cell:>14}" for cell in row[1:]) for row in rows]


def _against_chance(conn: sqlite3.Connection, mode: str, now: datetime) -> str:
    results = chance_profits(conn, mode, now)
    if not results:
        return "-"
    profit = account(conn, mode, latest_prices(conn), now).net - CAPITAL
    return f"{sum(profit > other for other in results) / len(results):.0%}"


def chance_profits(
    conn: sqlite3.Connection, mode: str, now: datetime, *, seed: int = SEED, count: int = RANDOM_TRADERS
) -> list[float]:
    """What random traders would have earned in place of this mode; empty if it has no position."""
    runs = conn.execute(
        "select id, started_at from run where id in (select run_id from price) order by started_at"
    ).fetchall()
    starts = [row["started_at"] for row in runs]

    def bet(position: Position) -> Bet:
        """Closed with the prices of the next run: without a run in between, the one before would be the opening."""
        ended = position.closed_at
        opened = max(bisect_right(starts, stamp(position.opened_at or now)), 1) - 1
        closed = len(runs) - 1 if ended is None else min(bisect_left(starts, stamp(ended)), len(runs) - 1)
        sides = [position.entry != "limit"]  # at the market: with half the spread and slippage
        if ended is not None:
            sides.append(position.exit_reason != "target")
        costs = paid(position, now) + sum(sides) * SLIPPAGE * position.size
        spreads = sum(sides) + (ended is None)  # an open position counts with the price of closing it
        return Bet(runs[opened]["id"], runs[closed]["id"], position.usd, position.size, costs, spreads)

    bets = [bet(position) for position in all_opened(conn, mode)]
    liquid = {
        row[0] for row in conn.execute("select distinct market from price where volume_usd >= ?", (RANDOM_MIN_VOLUME,))
    }
    prices: dict[int, dict[str, sqlite3.Row]] = {}
    for run in {run for bet in bets for run in (bet.opened, bet.closed)}:
        rows = conn.execute("select * from price where run_id = ? and bid > 0", (run,))
        prices[run] = {row["market"]: row for row in rows if row["market"] in liquid}
    return random_traders(bets, prices, seed=seed, count=count) if bets else []


def _forecast_lines(conn: sqlite3.Connection, settled: Sequence[Forecast]) -> list[str]:
    void = conn.execute(
        "select count(*) from settlement s join forecast f on f.id = s.forecast_id "
        "where s.came_true is null and not f.by_rule"
    ).fetchone()[0]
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
        f"{'kind of idea':<20}{'experiments':>12}{'forecasts':>11}{'came true':>11}{'base rate':>11}{'closed USD':>12}"
    )
    for item in ideas(conn):
        if item.experiments:
            shares = (f"{item.came_true:.0%}", f"{item.base_rate:.0%}") if item.forecasts else ("-", "-")
            lines.append(
                f"{item.idea:<20}{item.experiments:>12}{item.forecasts:>11}{shares[0]:>11}{shares[1]:>11}"
                f"{item.pnl:>12,.2f}"
            )
    return lines


def lessons_tested(conn: sqlite3.Connection) -> dict[str, int]:
    """The number of independent cases of every lesson that has any."""
    rows = conn.execute(
        "select e.lesson_id, count(*) from evidence e join forecast f on f.id = e.forecast_id "  # noqa: S608 - fixed words
        f"where {COUNTS} group by e.lesson_id order by e.lesson_id"
    )
    return dict(rows.fetchall())


def _rule_lines(conn: sqlite3.Connection, standings: Mapping[str, str | None]) -> list[str]:
    checked, promising, watched = conn.execute(
        "select (select count(distinct spec) from pattern), "
        "(select count(distinct spec) from pattern where promising), "
        "(select count(*) from watch where ended is null)"
    ).fetchone()
    tested = lessons_tested(conn)
    enough = sum(count >= MIN_CASES for count in tested.values())
    confirmed = sum(standing == "confirmed" for standing in standings.values())
    refuted = sum(standing == "refuted" for standing in standings.values())
    rules = settled_forecasts(conn, by_rule=True)
    low, high = (share * enough for share in CONFIRMED_BY_CHANCE)
    known = f"{confirmed} confirmed, {refuted} refuted" if standings or not tested else "the memory does not answer"
    return [
        f"Patterns checked against the past: {checked}, promising: {promising} (chance alone: about "
        f"{checked * PROMISING_BY_CHANCE:.1f})",
        f"Rules tested with new forecasts: {len(tested)} ({known}), of these {enough} with at least {MIN_CASES} "
        f"independent cases; chance alone would confirm {low:.1f} to {high:.1f}",
        f"Rules watched now: {watched}; all rules so far: {len(rules)} forecasts settled, "
        f"{sum(true for *_, true in rules)} came true",
    ]


def _by_volume(prices: Mapping[str, sqlite3.Row]) -> tuple[list[str], list[float]]:
    liquid = {market: row["volume_usd"] for market, row in prices.items() if row["volume_usd"] >= RANDOM_MIN_VOLUME}
    return list(liquid), list(accumulate(liquid.values()))
