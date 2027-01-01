import math
import random
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest
from silly_questions.daemon.client import DaemonUnavailable

from gambler.experiments import ExperimentRejected
from gambler.forecasts import settle_due
from gambler.history import History
from gambler.kraken import KrakenError
from gambler.memory import LessonUnreadable
from gambler.patterns import (
    MAX_WATCHED,
    Finding,
    Pattern,
    PatternRejected,
    Series,
    Term,
    check,
    examine,
    load_series,
    store,
    try_watched,
    watch,
)
from tests.conftest import T0
from tests.helpers import FakeKraken, candle, forecast, ticker

HOUR = timedelta(hours=1)


def pattern(*when: Term, scope: str = "BTC/USD", move: float = 1, hours: int = 1, interval: Any = 60) -> Pattern:
    return Pattern(scope, interval, when or (Term("change", 1, "at_least", 1),), move, hours)


def series(closes: Sequence[float], *, start: datetime = T0, volumes: Sequence[float] | None = None) -> Series:
    """Hourly candles that open at the close before; the unfinished one is added."""
    volumes = volumes or [1.0] * len(closes)
    before = [closes[0], *closes]
    candles = [
        candle(start + HOUR * i, b, max(b, c), min(b, c), c, v)
        for i, (b, c, v) in enumerate(zip(before, closes, volumes, strict=False))
    ]
    return Series([*candles, candle(start + HOUR * len(closes), 1, 1, 1, 1)], 60)


def found(p: Pattern, closes: Sequence[float], **others: Sequence[float]) -> Finding | None:
    return examine(p, {"BTC/USD": series(closes), **{f"{n}/USD": series(c) for n, c in others.items()}})


def hits_at(term: Term, closes: Sequence[float], volumes: Sequence[float] | None = None, btc: Any = None) -> list[int]:
    """The candles at whose end the condition is met."""
    own = series(closes, volumes=volumes)
    result = []
    for i in range(len(closes) - 1):
        # the price moves by a known amount after candle i only, so the finding tells whether i was a hit
        one = examine(Pattern("X/USD", 60, (term, Term("hour", 1, "at_least", (i + 1) % 24),
                                            Term("hour", 1, "at_most", (i + 1) % 24)), 1, 1),
                      {"BTC/USD": btc or own, "X/USD": own})  # fmt: skip
        if one is not None:
            result.append(i)
    return result


@pytest.mark.parametrize(
    ("term", "closes", "hits"),
    [
        (Term("change", 1, "at_least", 10), [100, 110, 110, 130, 100], [1, 3]),
        (Term("change", 2, "at_most", -9.9), [100, 100, 90, 90, 100], [2, 3]),
        (Term("from_high", 3, "at_most", -19.9), [100, 80, 80, 80, 80], [2, 3]),
        (Term("from_low", 2, "at_least", 20), [100, 100, 130, 130, 100], [2, 3]),
        (Term("from_average", 2, "at_least", 5), [100, 100, 130, 130, 100], [2]),
        (Term("range", 2, "at_least", 20), [100, 100, 130, 130, 130, 130], [2, 3]),
        (Term("rsi", 2, "at_least", 100), [100, 101, 102, 101, 101, 101], [2]),
        (Term("rsi", 2, "at_most", 50), [100, 100, 100, 99, 101, 101], [2, 3]),
        (Term("streak", 1, "at_least", 2), [100, 101, 102, 103, 102, 101], [2, 3]),
        (Term("streak", 1, "at_most", -2), [100, 99, 98, 98, 97, 96, 95], [2, 5]),
        (Term("hour", 1, "at_least", 3), [1, 1, 1, 1, 1], [2, 3]),
    ],
)
def test_the_signals_use_only_what_was_known_at_the_time(term: Term, closes: list[float], hits: list[int]) -> None:
    assert hits_at(term, closes) == hits


def test_volume_is_compared_with_the_time_before() -> None:
    term = Term("volume", 1, "at_least", 3)
    assert hits_at(term, [100] * 6, [1, 1, 5, 5, 1, 1]) == [2]  # the second time it is less unusual: 5 to 7/3
    assert hits_at(term, [100] * 4, [0, 0, 5, 5]) == []  # nothing to compare with, then 5 to 5/3


def test_the_weekday_is_that_of_the_end_of_the_candle() -> None:
    monday = series([100, 101] * 60, start=datetime(2027, 1, 2, 23, tzinfo=T0.tzinfo))
    finding = examine(pattern(Term("weekday", 1, "at_most", 0)), {"BTC/USD": monday})
    assert finding is not None and finding.hits == 24


def test_bitcoin_can_lead_other_coins() -> None:
    btc, coin = [100, 110, 110, 110, 110], [100, 100, 110, 110, 110]
    leads = found(pattern(Term("btc_change", 1, "at_least", 5), scope="X/USD", move=5), btc, X=coin)
    assert leads is not None and (leads.hits, leads.share, leads.base_rate) == (1, 1.0, 0.25)
    stronger = found(pattern(Term("versus_btc", 1, "at_least", 5), scope="X/USD"), btc, X=coin)
    assert stronger is not None and stronger.hits == 1  # the hour in which only the coin rose
    late = {"BTC/USD": series([100, 110], start=T0 + 9 * HOUR), "X/USD": series(coin)}
    assert examine(pattern(Term("btc_change", 1, "at_least", -99), scope="X/USD"), late) is None
    early = {"BTC/USD": series(btc), "X/USD": series(coin)}
    assert examine(pattern(Term("versus_btc", 5, "at_least", -99), scope="X/USD"), early) is None


def test_hits_at_the_same_time_are_one_event_however_many_coins_show_it() -> None:
    closes = [100, 110, 100, 100, 100, 100, 110, 100, 100]
    finding = found(pattern(Term("change", 1, "at_least", 5), scope="top20", hours=2, move=-5), closes, X=closes)
    assert finding is not None
    assert (finding.hits, finding.windows) == (4, 2)
    assert finding.share == 1.0
    assert finding.mean_move == pytest.approx((100 / 110 - 1) * 100)
    assert finding.since == T0 + HOUR


def test_only_the_first_moment_of_a_window_counts() -> None:
    # after a fall by 5 % the price recovers at once, or it falls on: many hits, but one event
    at_once, falls_on = [100, 95, 100, 100, 100, 100], [100, 95, 90, 85, 80, 80]
    finding = found(pattern(Term("change", 1, "at_most", -4.9), hours=4), [*at_once, *falls_on, 100, 100, 100, 100])
    assert finding is not None
    assert (finding.hits, finding.windows, finding.share) == (5, 2, 0.5)


@pytest.mark.parametrize(("rsi", "op", "move"), [(30, "at_most", 1), (70, "at_least", -1), (70, "at_least", 1)])
def test_without_any_rule_in_the_market_patterns_have_no_advantage(rsi: float, op: Any, move: float) -> None:
    rng = random.Random(7)  # noqa: S311 - prices for a test
    found_ones = []
    for _ in range(120):
        closes = [100.0]
        for _ in range(719):
            closes.append(closes[-1] * math.exp(rng.gauss(0, 0.008)))
        finding = found(pattern(Term("rsi", 14, op, rsi), move=move, hours=4), closes)
        assert finding is not None
        found_ones.append(finding)
    advantage = sum(finding.share - finding.base_rate for finding in found_ones) / len(found_ones)
    assert abs(advantage) < 0.025
    assert sum(finding.promising for finding in found_ones) / len(found_ones) < 0.06


def test_a_rule_that_worked_only_in_the_past_is_not_promising() -> None:
    up, flat = [100, 105, 110], [100, 105, 105]
    works = found(pattern(Term("change", 1, "at_least", 4.9)), [x for _ in range(40) for x in up])
    assert works is not None and works.windows >= 20
    faded = found(pattern(Term("change", 1, "at_least", 4.9)), [x for i in range(60) for x in (up if i < 45 else flat)])
    assert faded is not None
    assert faded.halves[0] > faded.halves[1]


@pytest.mark.parametrize(
    ("windows", "share", "halves", "promising"),
    [
        (30, 0.8, (0.3, 0.3), True),
        (19, 1.0, (0.3, 0.3), False),
        (30, 0.6, (0.1, 0.1), False),
        (30, 0.8, (0.6, -0.01), False),
    ],
)
def test_what_is_promising(windows: int, share: float, halves: tuple[float, float], promising: bool) -> None:
    assert Finding(99, windows, share, 0.5, halves, 1, T0).promising is promising


def test_what_never_happened_or_has_no_history_has_no_finding() -> None:
    assert found(pattern(Term("change", 1, "at_least", 50)), [100] * 9) is None
    assert found(pattern(hours=200), [100] * 9) is None


@pytest.mark.parametrize(
    ("wrong", "message"),
    [
        (Pattern("BTC/USD", 60, (), 1, 1), "1 to 4"),
        (pattern(Term("change", 201, "at_least", 1)), "1 to 200"),
        (pattern(move=0), "move_pct"),
        (pattern(move=-100), "move_pct"),
        (pattern(hours=0), "hours"),
        (pattern(hours=201), "hours"),
        (pattern(hours=25, interval=1440), "hours"),
        (pattern(hours=31 * 24, interval=1440), "hours"),  # no forecast can test it
    ],
)
def test_patterns_that_cannot_be_checked_are_refused(wrong: Pattern, message: str) -> None:
    with pytest.raises(PatternRejected, match=message):
        check(wrong)
    check(pattern(hours=48, interval=1440))


def test_a_pattern_survives_the_book_and_can_be_read() -> None:
    p = pattern(Term("rsi", 14, "at_most", 30), Term("hour", 1, "at_least", 12), move=-2, hours=24, interval=1440)
    assert Pattern.load(p.dump()) == p
    assert p.text == (
        "BTC/USD, daily candles: when hour(1) at_least 12 and rsi(14) at_most 30, then at least -2 % in 24 h"
    )


def test_a_coin_without_an_answer_is_left_out_unless_it_was_asked_for() -> None:
    kraken = FakeKraken(T0)
    kraken.broken["ETH/USD"] = KrakenError("no answer")
    coins = ["X/USD", "ETH/USD", "BTC/USD"]
    assert set(load_series(History(kraken), pattern(scope="top20"), coins)) == {"BTC/USD", "X/USD"}
    with pytest.raises(KrakenError):
        load_series(History(kraken), pattern(scope="ETH/USD"), coins)


# ---- watched rules ----------------------------------------------------------------------------

RISES = pattern(Term("change", 1, "at_least", 5), scope="top20", move=2, hours=3)
FOUND = Finding(40, 30, 0.7, 0.4, (0.3, 0.3), 1.5, T0)
Standing = Callable[[str], str | None]


def watched(book: sqlite3.Connection, p: Pattern = RISES, lesson: str = "lesson_a") -> str:
    pattern_id = store(book, 1, p, FOUND, T0)
    watch(book, pattern_id, "exp_1", lesson, "untested", T0)
    return pattern_id


def risen(now: datetime, *coins: str) -> FakeKraken:
    """These coins rose by 10 % in the last full hour."""
    kraken = FakeKraken(now)
    last = now.replace(minute=0)
    kraken.at = lambda market, end: 110 if market in coins and end >= last else 100
    return kraken


def run(
    book: sqlite3.Connection, kraken: FakeKraken, standing: Standing = lambda _: "open", **quotes: Any
) -> list[Any]:
    tickers = {"BTC/USD": ticker(100, 9e6), "ETH/USD": ticker(110, 5e6), "X/USD": ticker(110, 1e6), **quotes}
    try_watched(book, History(kraken), 1, tickers, standing, kraken.now)
    return book.execute("select * from forecast order by made_at, rowid").fetchall()


def test_the_script_tests_a_rule_when_its_condition_is_met(book: sqlite3.Connection) -> None:
    pattern_id = watched(book)
    assert run(book, risen(T0)) == []
    [row] = run(book, risen(T0 + HOUR / 2, "ETH/USD"))
    assert (row["market"], row["move_pct"], row["hours"], row["by_rule"]) == ("ETH/USD", "2", 3, 1)
    assert (row["probability"], row["experiment_id"], row["price"]) == (0.7, "exp_1", "110")
    assert pattern_id in row["reasoning"]
    assert book.execute("select lesson_id from forecast_lesson").fetchone()[0] == "lesson_a"
    assert len(run(book, risen(T0 + HOUR, "X/USD"))) == 1  # the first test still runs
    assert len(run(book, risen(T0 + 4 * HOUR, "X/USD"))) == 2


@pytest.mark.parametrize(("standing", "ended"), [("refuted", "refuted"), (None, "replaced or unknown")])
def test_a_refuted_rule_is_not_tested_again(book: sqlite3.Connection, standing: str | None, ended: str) -> None:
    watched(book)
    assert run(book, risen(T0, "ETH/USD"), lambda _: standing) == []
    assert book.execute("select ended from watch").fetchone()[0] == ended
    assert run(book, risen(T0, "ETH/USD")) == []


def test_the_agent_cannot_hold_up_the_test_of_a_rule(book: sqlite3.Connection) -> None:
    watched(book)
    misfit = forecast(book, T0, market="ETH/USD", move_pct=-3, hours=720)
    assert [row["by_rule"] for row in run(book, risen(T0, "ETH/USD"))] == [0, 1]
    settle_due(book, History(FakeKraken(T0 + 750 * HOUR)), 1, T0 + 750 * HOUR)
    assert misfit not in {row[0] for row in book.execute("select forecast_id from evidence")}


def test_a_memory_with_a_problem_leaves_the_rules_for_the_next_run(book: sqlite3.Connection) -> None:
    def unavailable(lesson_id: str) -> None:
        raise DaemonUnavailable("internal")

    watched(book)
    assert run(book, risen(T0, "ETH/USD"), unavailable) == []
    assert len(run(book, risen(T0, "ETH/USD"))) == 1


def test_a_lesson_that_cannot_be_read_does_not_hold_up_the_other_rules(book: sqlite3.Connection) -> None:
    def standing(lesson_id: str) -> str:
        if lesson_id == "lesson_a":
            raise LessonUnreadable("internal")
        return "open"

    watched(book)
    watched(book, replace(RISES, hours=5), lesson="lesson_b")
    assert [row["hours"] for row in run(book, risen(T0, "ETH/USD"), standing)] == [5]
    assert book.execute("select count(*) from watch where ended is null").fetchone()[0] == 2


def test_the_same_pattern_has_one_spelling() -> None:
    a, b = Term("hour", 1, "at_least", 14), Term("change", 3, "at_most", -2)
    assert pattern(a, b) == pattern(b, a, a) == pattern(b, Term("hour", 9, "at_least", 14))
    assert pattern(b) != pattern(Term("change", 4, "at_most", -2))


def test_a_missed_chance_is_no_test(book: sqlite3.Connection) -> None:
    daily = pattern(Term("change", 1, "at_least", -99), move=2, hours=24, interval=1440)
    watched(book, daily)
    assert run(book, FakeKraken(T0 + timedelta(hours=1))) == []
    assert len(run(book, FakeKraken(T0 + timedelta(minutes=30)))) == 1


@pytest.mark.parametrize(("hours", "tested"), [(1, 0), (3, 1)])
def test_a_short_rule_is_not_tested_when_much_of_its_time_is_over(
    book: sqlite3.Connection, hours: int, tested: int
) -> None:
    watched(book, replace(RISES, hours=hours))
    assert len(run(book, risen(T0 + HOUR / 2, "ETH/USD"))) == tested
    assert len(run(book, risen(T0 + 9 * HOUR, "ETH/USD"))) == tested + 1


def test_every_coin_that_meets_the_condition_can_be_drawn(book: sqlite3.Connection) -> None:
    """Not always the most traded one: it moves less than the coins of which the base rate of the rule is made."""
    for i in range(30):
        watched(book, replace(RISES, hours=3 + i), lesson=f"lesson_{i}")
    assert {row["market"] for row in run(book, risen(T0, "ETH/USD", "X/USD"))} == {"ETH/USD", "X/USD"}


def test_coins_that_cannot_be_tested_are_passed_over(book: sqlite3.Connection) -> None:
    for i in range(30):  # the coins are drawn, so that one rule alone could miss the wide one
        watched(book, replace(RISES, hours=3 + i), lesson=f"lesson_{i}")
    kraken = risen(T0, "ETH/USD", "X/USD")
    wide = ticker(110, 5e6)
    rows = run(
        book, kraken, **{"ETH/USD": type(wide)(wide.ask * 2, wide.bid, wide.last, wide.volume_usd, wide.change_pct)}
    )
    assert [row["market"] for row in rows] == ["X/USD"] * 30


def test_a_failing_exchange_leaves_the_rule_for_the_next_run(book: sqlite3.Connection) -> None:
    watched(book)
    kraken = risen(T0, "ETH/USD")
    kraken.broken["BTC/USD"] = KrakenError("no answer")
    assert run(book, kraken) == []
    assert book.execute("select ended from watch").fetchone()[0] is None


def test_a_closed_market_cannot_be_tested(book: sqlite3.Connection) -> None:
    watched(book, pattern(Term("change", 1, "at_least", 5), scope="GONE/USD"))
    assert run(book, risen(T0, "GONE/USD")) == []


def test_what_can_be_watched(book: sqlite3.Connection) -> None:
    pattern_id = store(book, 1, RISES, FOUND, T0)
    book.execute("insert into experiment values ('exp_2', 1, 'q', 'h', 'trend', null, 'x')")
    book.execute("insert into conclusion values ('exp_2', 1, 'fails', 'no', 'x')")
    row = book.execute("select windows, share, base_rate, promising from pattern").fetchone()
    assert tuple(row) == (30, 0.7, 0.4, 1)
    for arguments, message in (
        (("pat_x", "exp_1", "lesson_a", "open"), "unknown pattern"),
        ((pattern_id, "exp_x", "lesson_a", "open"), "unknown experiment"),
        ((pattern_id, "exp_2", "lesson_a", "open"), "conclusion already"),
        ((pattern_id, "exp_1", "lesson_a", None), "does not know the lesson"),
        ((pattern_id, "exp_1", "lesson_a", "refuted"), "has refuted"),
    ):
        with pytest.raises((PatternRejected, ExperimentRejected), match=message):
            watch(book, *arguments, T0)
    watch(book, pattern_id, "exp_1", "lesson_a", "open", T0)
    with pytest.raises(PatternRejected, match="watched already"):
        watch(book, pattern_id, "exp_1", "lesson_b", "open", T0)
    again = watched(book, replace(RISES, hours=5), lesson="lesson_old")
    with pytest.raises(PatternRejected, match="watched already"):
        watched(book, replace(RISES, hours=5), lesson="lesson_new")
    book.execute("update watch set ended = 'refuted' where pattern_id = ?", (again,))
    with pytest.raises(PatternRejected, match="watched already"):
        watch(book, again, "exp_1", "lesson_new", "open", T0)
    book.execute("update watch set ended = 'replaced or unknown' where pattern_id = ?", (again,))
    watch(book, again, "exp_1", "lesson_new", "open", T0)  # the new version of the lesson
    book.execute("update watch set ended = 'withdrawn' where pattern_id = ?", (again,))
    with pytest.raises(PatternRejected, match="withdrawn"):
        watch(book, again, "exp_1", "lesson_new", "open", T0)
    with pytest.raises(PatternRejected, match="withdrawn"):
        watch(book, again, "exp_1", "lesson_right", "open", T0)  # would overwrite what was withdrawn
    checked = watched(book, replace(RISES, hours=5), lesson="lesson_right")  # the same condition in a new check
    assert checked != again
    with pytest.raises(PatternRejected, match="withdrawn"):
        watched(book, replace(RISES, hours=6), lesson="lesson_new")
    for i in range(MAX_WATCHED - 2):
        watched(book, replace(RISES, hours=10 + i), lesson=f"lesson_{i}")
    with pytest.raises(PatternRejected, match="no more than 40"):
        watched(book, replace(RISES, hours=100), lesson="lesson_too_many")
