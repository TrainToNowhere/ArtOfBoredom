"""Patterns: "when these conditions are met, then the price moves that far within so many hours".

``examine`` answers "what happened when …" with past prices, within seconds instead of weeks. It is a sieve, not a
proof: whoever checks enough patterns finds some that look good by chance. So the past never counts as evidence. A
promising pattern becomes a lesson in the memory, and ``try_watched`` then makes a forecast whenever its condition is
met. The script decides when a rule is tested, not the agent, who might choose only the moments that look good.
"""

import json
import random
import sqlite3
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, astuple, dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from silly_questions.daemon.client import DaemonUnavailable
from silly_questions.events.statistics import wilson_lower_bound

from gambler.book import stamp
from gambler.experiments import require_open
from gambler.forecasts import (
    MAX_HOURS,
    MAX_PROBABILITY,
    MIN_PROBABILITY,
    ForecastRejected,
    base_rate,
    check_price,
    history_interval,
    make_forecast,
)
from gambler.history import History
from gambler.kraken import Candle, Interval, KrakenError, Ticker
from gambler.memory import LessonUnreadable

BTC = "BTC/USD"
MOST_TRADED = "top20"
TOP = 20
MAX_TERMS = 4
MAX_LOOKBACK = 200  # candles
MIN_WINDOWS = 20  # fewer independent ones say nothing
MAX_WATCHED = 40
FRESH = timedelta(hours=1)  # a condition that was met longer ago, or a quarter of the horizon, is a missed chance
Signal = Literal[
    "change", "versus_btc", "btc_change", "from_high", "from_low", "from_average", "range", "volume", "rsi", "streak",
    "hour", "weekday",
]  # fmt: skip
_CLOCK = frozenset({"hour", "weekday"})
_WITHOUT_CANDLES = _CLOCK | {"streak"}
Hit = tuple[datetime, bool, float, float]  # when, came true, base rate of the coin, move in percent


class PatternRejected(Exception):
    """The pattern cannot be checked or watched."""


@dataclass(frozen=True)
class Term:
    signal: Signal
    candles: int
    op: Literal["at_least", "at_most"]
    value: float

    def __post_init__(self) -> None:
        if self.signal in _WITHOUT_CANDLES:
            object.__setattr__(self, "candles", 1)


@dataclass(frozen=True)
class Pattern:
    scope: str  # a market, or MOST_TRADED
    interval: Interval
    when: tuple[Term, ...]
    move_pct: float
    hours: int

    def __post_init__(self) -> None:
        """One spelling for the same pattern, so that a refuted one is known in any order of its conditions."""
        object.__setattr__(self, "when", tuple(sorted(set(self.when), key=astuple)))

    @property
    def text(self) -> str:
        terms = " and ".join(f"{t.signal}({t.candles}) {t.op} {t.value:g}" for t in self.when)
        candle = "hourly" if self.interval == 60 else "daily"
        return f"{self.scope}, {candle} candles: when {terms}, then at least {self.move_pct:+g} % in {self.hours} h"

    def dump(self) -> str:
        return json.dumps(asdict(self))

    @staticmethod
    def load(text: str) -> Pattern:
        raw = json.loads(text)
        return Pattern(**{**raw, "when": tuple(Term(**term) for term in raw["when"])})


@dataclass(frozen=True)
class Finding:
    hits: int
    windows: int  # hits that do not overlap, in all coins together
    share: float  # of the windows in which the expectation came true
    base_rate: float  # of the same coins, with or without the condition
    halves: tuple[float, float]  # advantage over the base rate in the older and the newer half
    mean_move: float  # in percent
    since: datetime

    @property
    def promising(self) -> bool:
        """Enough windows, better than the base rate beyond most of the chance, and in both halves of the time."""
        lower = wilson_lower_bound(round(self.share * self.windows), self.windows)
        return self.windows >= MIN_WINDOWS and lower > self.base_rate and min(self.halves) > 0


class Series:
    """The finished candles of a market as numbers."""

    def __init__(self, candles: Sequence[Candle], interval: Interval) -> None:
        length = timedelta(minutes=interval)
        finished = candles[:-1]
        self.ends = [candle.start + length for candle in finished]
        self.close = [float(candle.close) for candle in finished]
        self.high = [float(candle.high) for candle in finished]
        self.low = [float(candle.low) for candle in finished]
        self.volume = [float(candle.volume) for candle in finished]


def check(pattern: Pattern) -> None:
    if not 1 <= len(pattern.when) <= MAX_TERMS:
        raise PatternRejected(f"a pattern has 1 to {MAX_TERMS} conditions")
    if not all(1 <= term.candles <= MAX_LOOKBACK for term in pattern.when):
        raise PatternRejected(f"candles must be 1 to {MAX_LOOKBACK}")
    if pattern.move_pct == 0 or not -100 < pattern.move_pct < 1000:
        raise PatternRejected("move_pct must be above -100 and not 0")
    steps, rest = divmod(pattern.hours * 60, pattern.interval)
    if rest or not 1 <= steps <= MAX_LOOKBACK or pattern.hours > MAX_HOURS:
        raise PatternRejected("hours must be 1 to 200 with hourly candles, and full days up to 720 with daily ones")


def examine(pattern: Pattern, series: Mapping[str, Series]) -> Finding | None:
    """What followed whenever the condition was met; None if it never was. ``series`` has BTC and all coins asked for.

    Hits in the same hours show the same event, because coins mostly move together. So they are put into windows as long
    as the horizon, and every window has one vote, however many coins it holds. Only the first moment of a window votes:
    how often the condition is met again depends on what the price does next, so all moments together would be biased
    (after a fall that goes on there are many, after a quick recovery there is one). ``try_watched`` tests the same.
    """
    steps = pattern.hours * 60 // pattern.interval
    hits: list[Hit] = []
    begin, end = None, None
    for market in _scope(pattern, series):
        prices, btc = series[market], _btc(series)
        moves = [(after / before - 1) * 100 for before, after in zip(prices.close, prices.close[steps:], strict=False)]
        if not moves:
            continue
        reached = [_reaches(move, pattern.move_pct) for move in moves]
        usual = sum(reached) / len(reached)
        begin = min(begin or prices.ends[0], prices.ends[0])
        end = max(end or prices.ends[-1], prices.ends[-1])
        hits += [
            (prices.ends[i], reached[i], usual, moves[i]) for i in range(len(moves)) if _met(pattern, prices, btc, i)
        ]
    if not hits or begin is None or end is None:
        return None
    windows = _first_moments(sorted(hits), timedelta(hours=pattern.hours))
    middle = begin + (end - begin) / 2
    votes = [(w[0][0] < middle, _mean([h[1] for h in w]), _mean([h[2] for h in w])) for w in windows]
    halves = [_mean([share - usual for old, share, usual in votes if old is half]) for half in (True, False)]
    return Finding(
        hits=len(hits),
        windows=len(windows),
        share=_mean([share for _, share, _ in votes]),
        base_rate=min(max(_mean([usual for _, _, usual in votes]), MIN_PROBABILITY), MAX_PROBABILITY),
        halves=(halves[0], halves[1]),
        mean_move=_mean([_mean([h[3] for h in w]) for w in windows]),
        since=begin,
    )


def store(conn: sqlite3.Connection, run_id: int, pattern: Pattern, finding: Finding, now: datetime) -> str:
    pattern_id = f"pat_{uuid.uuid4().hex[:12]}"
    conn.execute(
        "insert into pattern(id, run_id, spec, windows, share, base_rate, promising, made_at) "
        "values (?, ?, ?, ?, ?, ?, ?, ?)",
        (pattern_id, run_id, pattern.dump(), finding.windows, finding.share, finding.base_rate, finding.promising)
        + (stamp(now),),
    )
    return pattern_id


def load_series(history: History, pattern: Pattern, markets: Sequence[str]) -> dict[str, Series]:
    """The candles a pattern needs; ``markets``: the most traded ones. A market that fails is left out."""
    found = {}
    for market in dict.fromkeys([BTC, *(markets[:TOP] if pattern.scope == MOST_TRADED else [pattern.scope])]):
        try:
            found[market] = Series(history.candles(market, pattern.interval), pattern.interval)
        except KrakenError:
            if market in (BTC, pattern.scope):
                raise
    return found


def watch(
    conn: sqlite3.Connection, pattern_id: str, experiment_id: str, lesson_id: str, standing: str | None, now: datetime
) -> None:
    if conn.execute("select 1 from pattern where id = ?", (pattern_id,)).fetchone() is None:
        raise PatternRejected(f"unknown pattern {pattern_id!r}")
    require_open(conn, experiment_id)
    if standing is None:
        raise PatternRejected(f"the memory does not know the lesson {lesson_id!r}; report it first")
    if standing == "refuted":
        raise PatternRejected(f"the memory has refuted the lesson {lesson_id!r} already")
    if conn.execute(
        "select 1 from watch w join pattern p on p.id = w.pattern_id where (w.ended is null or w.ended = 'refuted') "
        "and (w.lesson_id = ? or p.spec = (select spec from pattern where id = ?))",
        (lesson_id, pattern_id),
    ).fetchone():
        raise PatternRejected("this pattern or lesson is watched already, or was refuted")
    if conn.execute(
        "select 1 from watch where (lesson_id = ? or pattern_id = ?) and ended = 'withdrawn'", (lesson_id, pattern_id)
    ).fetchone():
        raise PatternRejected(
            "withdrawn, because the lesson does not describe the pattern; check it again and report a lesson that does"
        )
    if conn.execute("select count(*) from watch where ended is null").fetchone()[0] >= MAX_WATCHED:
        raise PatternRejected(f"no more than {MAX_WATCHED} rules can be watched")
    conn.execute(
        "insert or replace into watch(pattern_id, experiment_id, lesson_id, made_at) values (?, ?, ?, ?)",
        (pattern_id, experiment_id, lesson_id, stamp(now)),
    )


def try_watched(
    conn: sqlite3.Connection,
    history: History,
    run_id: int,
    tickers: Mapping[str, Ticker],
    standing: Callable[[str], str | None],
    now: datetime,
) -> None:
    """Make a forecast for every watched rule whose condition is met now, for one of the coins that meet it.

    Only one at a time: overlapping forecasts would not count as further evidence. Refuted rules are not tested again.
    The coin is drawn, because the base rate of the rule is that of all these coins, and the most traded one is calmer.
    """
    by_volume = sorted(tickers, key=lambda market: tickers[market].volume_usd, reverse=True)
    for row in conn.execute(
        "select w.*, p.spec, p.share from watch w join pattern p on p.id = w.pattern_id where w.ended is null"
    ).fetchall():
        try:
            state = standing(row["lesson_id"])
        except LessonUnreadable:
            continue
        except DaemonUnavailable:
            return  # the next run tries again
        if state in (None, "refuted"):
            ended = state or "replaced or unknown"
            conn.execute("update watch set ended = ? where pattern_id = ?", (ended, row["pattern_id"]))
            continue
        waiting = conn.execute(
            "select 1 from forecast f join forecast_lesson l on l.forecast_id = f.id "
            "where l.lesson_id = ? and f.by_rule and f.due_at > ?",
            (row["lesson_id"], stamp(now)),
        ).fetchone()
        if waiting is None:
            _test(conn, history, run_id, row, by_volume, tickers, now)


def _test(
    conn: sqlite3.Connection,
    history: History,
    run_id: int,
    row: sqlite3.Row,
    by_volume: Sequence[str],
    tickers: Mapping[str, Ticker],
    now: datetime,
) -> None:
    pattern = Pattern.load(row["spec"])
    try:
        series = load_series(history, pattern, by_volume)
    except KrakenError:
        return  # a later run tries again
    move = Decimal(str(pattern.move_pct))
    fresh = min(FRESH, timedelta(hours=pattern.hours) / 4)
    markets = _scope(pattern, series)
    random.Random(f"{run_id} {row['pattern_id']}").shuffle(markets)  # noqa: S311 - a fair draw, nothing to protect
    for market in markets:
        prices = series[market]
        last = len(prices.close) - 1
        if market not in tickers or last < 0 or now - prices.ends[last] >= fresh:
            continue
        if not _met(pattern, prices, _btc(series), last):
            continue
        try:
            check_price(tickers[market])
            usual = base_rate(history.candles(market, history_interval(pattern.hours)), move, pattern.hours)
        except ForecastRejected, KrakenError:
            continue
        make_forecast(
            conn, run_id, row["experiment_id"], market, move, pattern.hours,
            min(max(row["share"], MIN_PROBABILITY), MAX_PROBABILITY),
            f"test of the watched rule {row['pattern_id']}: {pattern.text}", [row["lesson_id"]],
            price=tickers[market].last, base_rate=usual, now=now, by_rule=True,
        )  # fmt: skip
        return


def _scope(pattern: Pattern, series: Mapping[str, Series]) -> list[str]:
    return list(series) if pattern.scope == MOST_TRADED else [pattern.scope]


def _btc(series: Mapping[str, Series]) -> dict[datetime, tuple[Series, int]]:
    return {end: (series[BTC], i) for i, end in enumerate(series[BTC].ends)}


def _met(pattern: Pattern, prices: Series, btc: Mapping[datetime, tuple[Series, int]], i: int) -> bool:
    for term in pattern.when:
        value = _value(term, prices, btc, i)
        if value is None or not (value >= term.value if term.op == "at_least" else value <= term.value):
            return False
    return True


def _value(term: Term, prices: Series, btc: Mapping[datetime, tuple[Series, int]], i: int) -> float | None:
    """The signal at the end of candle ``i``, from this candle and earlier ones only; None if there are too few."""
    end, n = prices.ends[i], term.candles
    if term.signal in _CLOCK:
        return float(end.hour if term.signal == "hour" else end.weekday())
    if term.signal in ("btc_change", "versus_btc"):
        if end not in btc:
            return None
        other = _change(*btc[end], n)
        own = _change(prices, i, n) if term.signal == "versus_btc" else 0.0
        if other is None or own is None:
            return None
        return own - other if term.signal == "versus_btc" else other
    if term.signal in ("change", "rsi", "streak"):
        if term.signal == "change":
            return _change(prices, i, n)
        return _rsi(prices, i, n) if term.signal == "rsi" else _streak(prices, i)
    return _in_range(term.signal, prices, i, n)


def _in_range(signal: str, prices: Series, i: int, n: int) -> float | None:
    first = i - n + 1
    if first < 0:
        return None
    close, high, low = prices.close[i], max(prices.high[first : i + 1]), min(prices.low[first : i + 1])
    if signal == "from_high":
        return (close / high - 1) * 100
    if signal == "from_low":
        return (close / low - 1) * 100
    if signal == "from_average":
        return (close / _mean(prices.close[first : i + 1]) - 1) * 100
    if signal == "range":
        return (high / low - 1) * 100
    before = prices.volume[max(first - 10 * n, 0) : first]  # volume: compared with up to ten times as many before
    usual = _mean(before) if len(before) >= n else 0.0
    return _mean(prices.volume[first : i + 1]) / usual if usual else None


def _change(prices: Series, i: int, n: int) -> float | None:
    return (prices.close[i] / prices.close[i - n] - 1) * 100 if i >= n else None


def _rsi(prices: Series, i: int, n: int) -> float | None:
    if i < n:
        return None
    changes = [prices.close[k] - prices.close[k - 1] for k in range(i - n + 1, i + 1)]
    up, down = sum(c for c in changes if c > 0), -sum(c for c in changes if c < 0)
    return 100 * up / (up + down) if up + down else 50.0


def _streak(prices: Series, i: int) -> float:
    """How many candles in a row rose (positive) or fell (negative)."""
    count = 0
    while i - abs(count) >= 1:
        k = i - abs(count)
        change = prices.close[k] - prices.close[k - 1]
        step = (change > 0) - (change < 0)
        if step == 0 or count * step < 0:
            break
        count += step
    return float(count)


def _reaches(move: float, wanted: float) -> bool:
    return move >= wanted if wanted > 0 else move <= wanted


def _first_moments(hits: Sequence[Hit], length: timedelta) -> list[list[Hit]]:
    """The hits of all coins at the beginning of each window; those later in the window are left out."""
    windows: list[list[Hit]] = []
    for hit in hits:
        if not windows or hit[0] >= windows[-1][0][0] + length:
            windows.append([hit])
        elif hit[0] == windows[-1][0][0]:
            windows[-1].append(hit)
    return windows


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0
