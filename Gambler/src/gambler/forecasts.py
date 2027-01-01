"""Forecasts: "in ``hours`` hours the price is at least ``move_pct`` % above (or below) now", with a probability.

The price can also be the relation of two coins: ETH/USD versus BTC/USD rises if ETH does better than BTC.

The script fixes price, time and base rate when a forecast is made, and settles it with the price at its due time, no
matter when the settling run happens. A settled forecast is evidence for the lessons it named beforehand, but only if
it does not overlap another one that already counts for the lesson, in any market: coins mostly move together, so
forecasts of the same hours show the same event.
"""

import math
import re
import sqlite3
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from silly_questions.events.statistics import wilson_lower_bound
from silly_questions.retrieval.lessons import MIN_CASES, Z

from gambler.book import parse, stamp, transaction
from gambler.history import History
from gambler.kraken import Candle, Interval, KrakenError, Ticker

MAX_HOURS = 30 * 24
MIN_PROBABILITY, MAX_PROBABILITY = 0.01, 0.99
HOURLY_HISTORY_UP_TO = 48  # hours; longer horizons need the longer history of daily candles
MIN_WINDOWS = 30
MAX_OFFERS = 3
MAX_EVIDENCE = 10  # per run
MAX_REASONING = 500  # characters; the briefing shows it again
MAX_LESSONS = 5
MAX_SPREAD = Decimal("0.01")
MAX_OFF_MARKET = Decimal("0.005")
SAME_DUE = 4  # due times closer than this part of the horizon are the same time
SAME_MOVE = 2  # targets closer than this part of the move are the same target
_LESSON_ID = re.compile(r"lesson_\w+")
COUNTS = "(f.by_rule or e.lesson_id not in (select lesson_id from watch))"  # of a watched rule only the script's tests
_LESSONS = "select lesson_id from forecast_lesson where forecast_id = ?"

Reported = Callable[[str], set[datetime] | None]  # situations already in the memory; None: it does not know the lesson


class ForecastRejected(Exception):
    """The forecast could not be measured later."""


@dataclass(frozen=True)
class Evidence:
    lesson_id: str
    forecast_id: str
    began_at: str
    stance: Literal["supports", "contradicts"]


def history_interval(hours: int) -> Interval:
    return 60 if hours <= HOURLY_HISTORY_UP_TO else 1440


def base_rate(candles: Sequence[Candle], move_pct: Decimal, hours: int) -> float:
    """How often the price moved at least that far after ``hours`` in the past, limited to 0.01 … 0.99.

    A horizon between two whole candles, such as 60 hours with daily ones, lies between their rates.
    """
    if len(candles) < 2:
        raise ForecastRejected("this coin has no price history")
    closes = [candle.close for candle in candles[:-1]]  # the last candle is not finished
    steps = timedelta(hours=hours) / (candles[1].start - candles[0].start)
    lower, upper = math.floor(steps), math.ceil(steps)
    if len(closes) - upper < MIN_WINDOWS:
        raise ForecastRejected(f"too little price history for {hours} hours: this coin is new, or the horizon too long")
    low, high = _share(closes, lower, move_pct), _share(closes, upper, move_pct)
    return min(max(low + (high - low) * (steps - lower), MIN_PROBABILITY), MAX_PROBABILITY)


def _share(closes: Sequence[Decimal], steps: int, move_pct: Decimal) -> float:
    windows = list(zip(closes, closes[steps:], strict=False))
    return sum(_reached(before, after, move_pct) for before, after in windows) / len(windows)


def check_forecast(move_pct: Decimal, hours: int, probability: float, reasoning: str, lessons: Sequence[str]) -> None:
    if not 1 <= hours <= MAX_HOURS:
        raise ForecastRejected(f"hours must be 1 to {MAX_HOURS}")
    if not MIN_PROBABILITY <= probability <= MAX_PROBABILITY:  # also refuses NaN
        raise ForecastRejected(f"probability must be {MIN_PROBABILITY} to {MAX_PROBABILITY}")
    if not math.isfinite(move_pct) or move_pct == 0 or move_pct <= -100:
        raise ForecastRejected("move_pct must be above -100 and not 0, e.g. 2.5 or -1")
    if not reasoning.strip():
        raise ForecastRejected("a forecast needs its reasoning")
    if len(reasoning) > MAX_REASONING:
        raise ForecastRejected(f"the reasoning must not be longer than {MAX_REASONING} characters")
    if len(lessons) > MAX_LESSONS:
        raise ForecastRejected(f"a forecast can test at most {MAX_LESSONS} lessons")
    for lesson in lessons:
        if not _LESSON_ID.fullmatch(lesson):
            raise ForecastRejected(f"{lesson!r} is not the id of a lesson (lesson_…)")


def check_price(ticker: Ticker) -> None:
    """Refuse a price that nobody trades at: the next trade would move it, and predicting that is no achievement."""
    if ticker.bid <= 0 or ticker.ask / ticker.bid - 1 > MAX_SPREAD:
        raise ForecastRejected(f"too few traders: ask and bid are more than {MAX_SPREAD:.0%} apart")
    if not ticker.bid * (1 - MAX_OFF_MARKET) <= ticker.last <= ticker.ask * (1 + MAX_OFF_MARKET):
        raise ForecastRejected("the last trade is outdated: its price is outside of what is asked and bid now")


def check_new(
    conn: sqlite3.Connection,
    run_id: int,
    market: str,
    versus: str | None,
    move_pct: Decimal,
    hours: int,
    price: Decimal,
    now: datetime,
    lessons: Sequence[str],
    *,
    at_most: int,
) -> None:
    """Refuse a forecast that says nearly the same as an open one, and more than ``at_most`` of the agent in one run.

    Many equal forecasts would dominate the statistics without teaching more than one. The same forecast is allowed for
    a lesson that the open one does not name, because lessons cannot be added later.
    """
    made = conn.execute("select count(*) from forecast where run_id = ? and not by_rule", (run_id,)).fetchone()[0]
    if made >= at_most:
        raise ForecastRejected(f"no more than {at_most} forecasts in one run")
    due = now + timedelta(hours=hours)
    target = price * (1 + move_pct / 100)
    for row in conn.execute(
        "select * from forecast where due_at > ? and ((market = ?2 and versus is ?3) or (market = ?3 and versus = ?2))",
        (stamp(now), market, versus),
    ):
        other_move = Decimal(row["move_pct"])
        other_target = Decimal(row["price"]) * (1 + other_move / 100)
        rises = other_move > 0
        if row["market"] != market:  # the same comparison the other way round
            other_target, rises = 1 / other_target, not rises
        same_time = abs(parse(row["due_at"]) - due) <= timedelta(hours=max(hours, row["hours"])) / SAME_DUE
        nearest = min(abs(move_pct), abs(other_move)) / 100 / SAME_MOVE
        same_target = (move_pct > 0) == rises and abs(target / other_target - 1) < nearest
        named = {lesson for (lesson,) in conn.execute(_LESSONS, (row["id"],))}
        if same_time and same_target and named.issuperset(lessons):
            raise ForecastRejected(
                f"nearly the same forecast is open already: {row['id']}, at least {float(other_move):+g} % from "
                f"{float(row['price']):g}, due {row['due_at']}. A position can rest on it"
            )


def relation(candles: Sequence[Candle], others: Sequence[Candle]) -> list[Candle]:
    """The candles of one market divided by those of another one. Only the closing prices mean anything."""
    prices = {other.start: other.close for other in others}
    return [
        replace(candle, close=candle.close / prices[candle.start]) for candle in candles if prices.get(candle.start)
    ]


def make_forecast(
    conn: sqlite3.Connection,
    run_id: int,
    experiment_id: str,
    market: str,
    move_pct: Decimal,
    hours: int,
    probability: float,
    reasoning: str,
    lessons: Sequence[str],
    *,
    price: Decimal,
    base_rate: float,
    now: datetime,
    versus: str | None = None,
    by_rule: bool = False,
) -> str:
    check_forecast(move_pct, hours, probability, reasoning, lessons)
    forecast_id = f"fc_{uuid.uuid4().hex}"
    due = now + timedelta(hours=hours)
    with transaction(conn):
        conn.execute(
            "insert into forecast(id, run_id, experiment_id, by_rule, market, versus, move_pct, hours, probability, "
            "base_rate, price, made_at, due_at, reasoning) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (forecast_id, run_id, experiment_id, by_rule, market, versus, f"{move_pct:f}", hours, probability)
            + (base_rate, f"{price:f}", stamp(now), stamp(due), reasoning.strip()),
        )
        conn.executemany(
            "insert into forecast_lesson(forecast_id, lesson_id) values (?, ?)",
            [(forecast_id, lesson) for lesson in dict.fromkeys(lessons)],
        )
    return forecast_id


def settle_due(conn: sqlite3.Connection, history: History, run_id: int, now: datetime) -> None:
    """Settle every forecast that is due. If ``kraken`` fails, a forecast stays open for the next run."""
    due = conn.execute(
        "select * from forecast where due_at <= ? and id not in (select forecast_id from settlement) "
        "order by due_at, made_at, id",
        (stamp(now),),
    ).fetchall()
    for row in due:
        try:
            price = _price_at_due(history, row)
        except KrakenError as exc:
            if not exc.unknown_market:
                continue
            price = None
        came_true = _reached(Decimal(row["price"]), price, Decimal(row["move_pct"])) if price is not None else None
        with transaction(conn):
            conn.execute(
                "insert into settlement(forecast_id, run_id, settled_at, price, came_true) values (?, ?, ?, ?, ?)",
                (row["id"], run_id, stamp(now), f"{price:f}" if price is not None else None, came_true),
            )
            if came_true is not None:
                _add_evidence(conn, row["id"])


def _price_at_due(history: History, row: sqlite3.Row) -> Decimal | None:
    due, hours = parse(row["due_at"]), row["hours"]
    price = history.price_at(row["market"], due, hours)
    if row["versus"] is None or price is None:
        return price
    other = history.price_at(row["versus"], due, hours)
    return price / other if other else None


def next_evidence(conn: sqlite3.Connection, reported: Reported) -> list[Evidence]:
    """What the agent should report now: for each lesson the oldest evidence the memory does not have yet, the oldest
    ``MAX_EVIDENCE`` of these.

    One per lesson, because one report holds one situation per lesson. Evidence that was offered ``MAX_OFFERS`` times
    in vain is passed over, so that it does not block the later ones.
    """
    found: dict[str, Evidence] = {}
    for evidence, offered in _missing(conn, reported, known_lessons_only=True):
        if offered < MAX_OFFERS:
            found.setdefault(evidence.lesson_id, evidence)
    return sorted(found.values(), key=lambda item: item.began_at)[:MAX_EVIDENCE]


def mark_offered(conn: sqlite3.Connection, evidence: Iterable[Evidence]) -> None:
    conn.executemany(
        "update evidence set offered = offered + 1 where forecast_id = ? and lesson_id = ?",
        [(item.forecast_id, item.lesson_id) for item in evidence],
    )


def unreported(conn: sqlite3.Connection, reported: Reported) -> list[Evidence]:
    """All evidence that the memory does not have."""
    return [evidence for evidence, _ in _missing(conn, reported, known_lessons_only=False)]


def beats_fresh_rates(conn: sqlite3.Connection, lesson_id: str) -> bool:
    """Whether the evidence is also better than the base rates of the days on which it was collected.

    The memory compares it with the one base rate that a lesson got when it was made. If the market becomes livelier,
    large moves happen more often, with the rule or without it. Of a watched rule only the tests of the script count,
    also if the agent tested it before.
    """
    cases, came_true, rate = conn.execute(
        "select count(*), sum(s.came_true), avg(f.base_rate) from evidence e join forecast f on f.id = e.forecast_id "  # noqa: S608 - fixed words
        "join settlement s on s.forecast_id = f.id where e.lesson_id = ? "
        f"and {COUNTS}",
        (lesson_id,),
    ).fetchone()
    return bool(cases >= MIN_CASES and wilson_lower_bound(came_true, cases, Z) > rate)


def _missing(conn: sqlite3.Connection, reported: Reported, *, known_lessons_only: bool) -> list[tuple[Evidence, int]]:
    rows = conn.execute(
        "select e.lesson_id, e.forecast_id, f.made_at, s.came_true, e.offered from evidence e "  # noqa: S608 - fixed words
        "join forecast f on f.id = e.forecast_id join settlement s on s.forecast_id = f.id "
        f"where {COUNTS} order by e.lesson_id, f.made_at"
    ).fetchall()
    situations = {lesson: reported(lesson) for lesson in {row["lesson_id"] for row in rows}}
    missing = []
    for row in rows:
        known = situations[row["lesson_id"]]
        if (known is None and known_lessons_only) or (known is not None and parse(row["made_at"]) in known):
            continue
        stance: Literal["supports", "contradicts"] = "supports" if row["came_true"] else "contradicts"
        missing.append((Evidence(row["lesson_id"], row["forecast_id"], row["made_at"], stance), row["offered"]))
    return missing


def _add_evidence(conn: sqlite3.Connection, forecast_id: str) -> None:
    """A watched rule is tested by the script alone: whoever picks the moments picks the good ones."""
    conn.execute(
        "insert into evidence(forecast_id, lesson_id) "
        "select l.forecast_id, l.lesson_id from forecast_lesson l join forecast f on f.id = l.forecast_id "
        "where l.forecast_id = ? and (f.by_rule or l.lesson_id not in (select lesson_id from watch)) "
        "and not exists (select 1 from evidence e join forecast g on g.id = e.forecast_id "
        "where e.lesson_id = l.lesson_id and g.due_at > f.made_at and g.made_at < f.due_at)",
        (forecast_id,),
    )


def _reached(before: Decimal, after: Decimal, move_pct: Decimal) -> bool:
    target = before * (1 + move_pct / 100)
    return after >= target if move_pct > 0 else after <= target
