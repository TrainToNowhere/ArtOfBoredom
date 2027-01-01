import json
import sqlite3
from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from gambler.forecasts import (
    Evidence,
    ForecastRejected,
    base_rate,
    check_new,
    check_price,
    history_interval,
    mark_offered,
    next_evidence,
    relation,
    settle_due,
    unreported,
)
from gambler.history import History
from gambler.kraken import Candle, Interval, KrakenError, Ticker
from tests import helpers
from tests.conftest import T0


def hours(n: float) -> datetime:
    return T0 + timedelta(hours=n)


def series(start: datetime, minutes: int, closes: Sequence[float | str]) -> list[Candle]:
    return [
        Candle(start + timedelta(minutes=minutes * i), *([Decimal(str(close))] * 4), Decimal(1))
        for i, close in enumerate(closes)
    ]


class Prices:
    """Candles of every market; ``at`` gives the closing price by the time a candle ends."""

    def __init__(self, now: datetime, at: Any = lambda _: 100, *, first: datetime | None = None) -> None:
        self.now, self.at, self.first = now, at, first
        self.asked: list[tuple[str, int]] = []

    def candles(self, name: str, interval: Interval) -> list[Candle]:
        self.asked.append((name, interval))
        step = timedelta(minutes=interval)
        start = self.now.replace(minute=0) if interval == 60 else self.now.replace(second=0)
        starts = [start - step * i for i in range(720, -1, -1)]
        return [Candle(s, *([Decimal(str(self.at(s + step)))] * 4), Decimal(1)) for s in starts]


def forecast(
    book: sqlite3.Connection, at: float = 0, hours_: int = 4, move: str = "2", market: str = "BTC/USD", **more: Any
) -> str:
    return helpers.forecast(book, hours(at), move_pct=move, hours=hours_, market=market, base_rate=0.3, **more)


def settle(book: sqlite3.Connection, kraken: Any, at: float) -> list[tuple[str | None, bool | None]]:
    """The prices and results that this settlement added."""
    before = book.execute("select count(*) from settlement").fetchone()[0]
    settle_due(book, History(kraken), 1, hours(at))
    rows = book.execute("select price, came_true from settlement order by rowid limit -1 offset ?", (before,))
    return [(price, None if came_true is None else bool(came_true)) for price, came_true in rows]


def test_overlapping_forecasts_give_a_lesson_one_piece_of_evidence(book: sqlite3.Connection) -> None:
    a = forecast(book, at=0)
    forecast(book, at=1, market="ETH/USD")  # overlaps the first one, in another market
    c = forecast(book, at=5)
    settle_due(book, History(Prices(hours(10))), 1, hours(10))
    rows = book.execute("select forecast_id from evidence").fetchall()
    assert {row[0] for row in rows} == {a, c}


def test_a_forecast_settled_late_still_counts_if_it_overlaps_nothing(book: sqlite3.Connection) -> None:
    a = forecast(book, at=0, market="ETH/USD")
    c = forecast(book, at=5)

    class EthFails(Prices):
        def candles(self, name: str, interval: Interval) -> list[Candle]:
            if name == "ETH/USD":
                raise KrakenError("no answer")
            return super().candles(name, interval)

    settle_due(book, History(EthFails(hours(10))), 1, hours(10))
    settle_due(book, History(Prices(hours(11))), 1, hours(11))
    assert {row[0] for row in book.execute("select forecast_id from evidence")} == {a, c}


def test_the_agent_is_asked_for_one_report_per_lesson_the_oldest_first(book: sqlite3.Connection) -> None:
    a = forecast(book, at=0, move="-1", lessons=["lesson_a", "lesson_b"])
    c = forecast(book, at=5)
    settle_due(book, History(Prices(hours(10), lambda _: 105)), 1, hours(10))
    nothing = next_evidence(book, lambda _: set())
    assert nothing == [
        Evidence("lesson_a", a, "2027-01-01T00:00:00Z", "contradicts"),
        Evidence("lesson_b", a, "2027-01-01T00:00:00Z", "contradicts"),
    ]
    after_the_first = next_evidence(book, lambda _: {T0})
    assert after_the_first == [Evidence("lesson_a", c, "2027-01-01T05:00:00Z", "supports")]


def test_evidence_the_memory_never_takes_does_not_block_a_lesson_forever(book: sqlite3.Connection) -> None:
    a, c = forecast(book, at=0), forecast(book, at=5)
    settle_due(book, History(Prices(hours(10))), 1, hours(10))
    for _ in range(3):
        offered = next_evidence(book, lambda _: set())
        assert [e.forecast_id for e in offered] == [a]
        mark_offered(book, offered)
    assert [e.forecast_id for e in next_evidence(book, lambda _: set())] == [c]
    assert [e.forecast_id for e in unreported(book, lambda _: set())] == [a, c]


def test_evidence_for_a_lesson_the_memory_does_not_know_is_not_offered(book: sqlite3.Connection) -> None:
    forecast(book)
    settle_due(book, History(Prices(hours(5))), 1, hours(5))
    assert next_evidence(book, lambda _: None) == []
    assert len(unreported(book, lambda _: None)) == 1


def test_what_the_agent_picked_is_not_offered_once_the_script_tests_the_rule(book: sqlite3.Connection) -> None:
    forecast(book, at=0)
    ruled = forecast(book, at=5, by_rule=True)
    settle_due(book, History(Prices(hours(10))), 1, hours(10))
    assert len(unreported(book, lambda _: set())) == 2
    book.execute("insert into pattern values ('pat_1', 1, 'x', 30, 0.6, 0.5, 1, 'x')")
    book.execute("insert into watch values ('pat_1', 'exp_1', 'lesson_a', 'x', null)")
    assert [e.forecast_id for e in next_evidence(book, lambda _: set())] == [ruled]
    assert [e.forecast_id for e in unreported(book, lambda _: set())] == [ruled]


def test_a_lesson_named_twice_counts_once(book: sqlite3.Connection) -> None:
    forecast(book, lessons=["lesson_a", "lesson_a"])
    settle_due(book, History(Prices(hours(5))), 1, hours(5))
    assert len(next_evidence(book, lambda _: set())) == 1


def test_the_price_at_the_due_time_decides_not_that_of_the_settling_run(book: sqlite3.Connection) -> None:
    forecast(book, hours_=4)
    prices = Prices(hours(13), lambda end: 103 if end <= hours(4) else 50)
    assert settle(book, prices, 13) == [("103", True)]
    assert settle(book, prices, 13) == []


def test_older_due_times_use_coarser_candles(book: sqlite3.Connection) -> None:
    forecast(book, hours_=4)
    prices = Prices(hours(40), lambda end: 103 if end <= hours(4) else 50)
    assert settle(book, prices, 40) == [("103", True)]
    assert prices.asked == [("BTC/USD", 1), ("BTC/USD", 15)]


def test_a_late_settlement_uses_no_price_from_long_before_the_due_time(book: sqlite3.Connection) -> None:
    forecast(book, at=59 / 60, hours_=1)
    prices = Prices(hours(14), lambda end: 105 if end >= hours(1.2) else 100)
    assert settle(book, prices, 14) == [("105", True)]  # due at 01:59, the price of 01:45


def test_after_weeks_only_hourly_prices_are_left_which_are_too_coarse_for_a_short_horizon(
    book: sqlite3.Connection,
) -> None:
    forecast(book, at=0.5, hours_=1)
    forecast(book, at=0.5, hours_=48)
    assert settle(book, Prices(hours(24 * 20)), 24 * 20) == [(None, None), ("100", False)]


def test_nothing_is_settled_before_it_is_due(book: sqlite3.Connection) -> None:
    forecast(book, hours_=4)
    assert settle(book, Prices(hours(3.9)), 3.9) == []


@pytest.mark.parametrize(
    ("move", "price", "came_true"),
    [("2", "102", True), ("2", "101.99", False), ("-2", "98", True), ("-2", "98.01", False), ("0.1", "100.1", True)],
)
def test_the_limit_itself_counts(book: sqlite3.Connection, move: str, price: str, came_true: bool) -> None:
    forecast(book, move=move)
    assert settle(book, Prices(hours(5), lambda _: price), 5) == [(price, came_true)]


def test_a_forecast_without_a_price_is_void_and_blocks_nothing(book: sqlite3.Connection) -> None:
    forecast(book, hours_=1)
    later = 24 * 40
    c = forecast(book, at=later)
    assert settle(book, Prices(hours(later + 5)), later + 5) == [(None, None), ("100", False)]
    assert [e.forecast_id for e in next_evidence(book, lambda _: set())] == [c]


def test_a_market_that_stopped_before_the_due_time_makes_the_forecast_void(book: sqlite3.Connection) -> None:
    forecast(book, hours_=4)
    assert settle(book, Prices(hours(2)), 5) == [(None, None)]


@pytest.mark.parametrize(("message", "settled"), [("EQuery:Unknown asset pair", 1), ("no answer", 0)])
def test_a_delisted_market_is_void_but_a_failing_kraken_is_asked_again(
    book: sqlite3.Connection, message: str, settled: int
) -> None:
    class Failing:
        def candles(self, name: str, interval: Interval) -> list[Candle]:
            raise KrakenError(message)

    forecast(book)
    assert len(settle(book, Failing(), 5)) == settled


@pytest.mark.parametrize(
    "wrong",
    [
        {"hours_": 0},
        {"hours_": 721},
        {"probability": 0.0},
        {"probability": 1.0},
        {"probability": float("nan")},
        {"move": "0"},
        {"move": "-100"},
        {"move": "NaN"},
        {"reasoning": " "},
        {"reasoning": "x" * 501},
        {"lessons": ["ans_1"]},
        {"lessons": [f"lesson_{i}" for i in range(6)]},
    ],
)
def test_forecasts_that_cannot_be_measured_are_refused(book: sqlite3.Connection, wrong: dict[str, Any]) -> None:
    with pytest.raises(ForecastRejected):
        forecast(book, **wrong)
    assert book.execute("select count(*) from forecast").fetchone()[0] == 0


def test_the_base_rate_is_the_share_of_past_windows() -> None:
    closes = [100, 102] * 20 + [100, 999]  # the last candle is unfinished and must not count
    candles = series(T0, 60, closes)
    assert base_rate(candles, Decimal(2), 1) == pytest.approx(20 / 40)
    assert base_rate(candles, Decimal(-1), 1) == pytest.approx(20 / 40)
    assert base_rate(candles, Decimal(2), 2) == 0.01  # never happened, but that proves no impossibility
    assert base_rate(candles, Decimal(-50), 2) == 0.01
    assert base_rate(series(T0, 60, range(100, 200)), Decimal("0.001"), 1) == 0.99


def test_long_horizons_use_daily_candles() -> None:
    assert [history_interval(h) for h in (1, 48, 49, 720)] == [60, 60, 1440, 1440]
    daily = series(T0, 1440, [100, 100, 103] * 20)
    assert base_rate(daily, Decimal(3), 72) == 0.01
    assert base_rate(daily, Decimal(3), 49) == pytest.approx(19 / 57, abs=0.02)


def test_a_horizon_between_two_candles_lies_between_their_rates() -> None:
    daily = series(T0, 1440, [100, 100, 103] * 20)
    rates = [base_rate(daily, Decimal(3), hours_) for hours_ in (48, 60, 72)]
    assert rates[1] == pytest.approx((rates[0] + rates[2]) / 2, abs=0.01)


def test_a_new_coin_has_too_little_history() -> None:
    with pytest.raises(ForecastRejected, match="history"):
        base_rate(series(T0, 60, [100] * 20), Decimal(1), 1)
    with pytest.raises(ForecastRejected, match="no price history"):
        base_rate(series(T0, 60, [100]), Decimal(1), 1)


def test_the_stored_forecast_is_complete(book: sqlite3.Connection) -> None:
    forecast_id = forecast(book, move="-1.5")
    row = dict(book.execute("select * from forecast").fetchone())
    assert json.loads(json.dumps(row)) == {
        "id": forecast_id,
        "run_id": 1,
        "experiment_id": "exp_1",
        "by_rule": 0,
        "market": "BTC/USD",
        "versus": None,
        "move_pct": "-1.5",
        "hours": 4,
        "probability": 0.6,
        "base_rate": 0.3,
        "price": "100",
        "made_at": "2027-01-01T00:00:00Z",
        "due_at": "2027-01-01T04:00:00Z",
        "reasoning": "why",
    }


@pytest.mark.parametrize(
    ("move", "hours_", "market", "price", "at", "refused"),
    [
        ("2", 24, "BTC/USD", 100, 0.5, True),  # the same half an hour later
        ("2.5", 20, "BTC/USD", 100, 0.5, True),
        ("-2", 24, "BTC/USD", 100, 0.5, False),  # the other direction
        ("4", 24, "BTC/USD", 100, 0.5, False),  # another target
        ("2", 24, "BTC/USD", 103, 0.5, False),  # the same move, but the price has changed
        ("2", 6, "BTC/USD", 100, 0.5, False),  # another horizon
        ("2", 24, "BTC/USD", 100, 10, False),  # much later
        ("2", 24, "ETH/USD", 100, 0.5, False),
        ("2", 24, "BTC/USD", 100, 25, False),  # the first one is due already
    ],
)
def test_a_forecast_that_says_nearly_the_same_as_an_open_one_is_refused(
    book: sqlite3.Connection, move: str, hours_: int, market: str, price: int, at: float, refused: bool
) -> None:
    first = forecast(book, hours_=24)
    try:
        check_new(book, 2, market, None, Decimal(move), hours_, Decimal(price), hours(at), [], at_most=9)
    except ForecastRejected as exc:
        assert refused and first in str(exc)
    else:
        assert not refused


def test_the_mode_limits_the_forecasts_of_the_agent_in_one_run(book: sqlite3.Connection) -> None:
    forecast(book, market="RULE/USD", by_rule=True)  # made by the script
    for i in range(3):
        check_new(book, 1, f"C{i}/USD", None, Decimal(1), 1, Decimal(1), T0, [], at_most=3)
        forecast(book, market=f"C{i}/USD")
    with pytest.raises(ForecastRejected, match="no more than 3"):
        check_new(book, 1, "NEW/USD", None, Decimal(1), 1, Decimal(1), T0, [], at_most=3)


def test_a_comparison_of_two_coins_is_no_repetition_of_a_forecast_for_one(book: sqlite3.Connection) -> None:
    forecast(book, market="ETH/USD", versus="BTC/USD")
    for move, refused in ((-2, True), (2, False), (-9, False)):  # the same comparison the other way round
        try:
            check_new(book, 2, "BTC/USD", "ETH/USD", Decimal(move), 4, Decimal("0.01"), T0, [], at_most=9)
        except ForecastRejected:
            assert refused
        else:
            assert not refused
    for versus, refused in ((None, False), ("DOGE/USD", False), ("BTC/USD", True)):
        try:
            check_new(book, 2, "ETH/USD", versus, Decimal(2), 4, Decimal(100), T0, [], at_most=9)
        except ForecastRejected:
            assert refused
        else:
            assert not refused


@pytest.mark.parametrize(
    ("eth", "btc", "result"),
    [(110, 100, ("1.1", True)), (110, 110, ("1", False)), (90, 80, ("1.125", True)), (100, 0, (None, None))],
)
def test_a_pair_is_settled_with_the_relation_of_its_prices(
    book: sqlite3.Connection, eth: int, btc: int, result: tuple[str | None, bool | None]
) -> None:
    forecast(book, market="ETH/USD", versus="BTC/USD", price=1)

    class Two(Prices):
        def candles(self, name: str, interval: Interval) -> list[Candle]:
            self.at = lambda _: eth if name == "ETH/USD" else btc
            return super().candles(name, interval)

    assert settle(book, Two(hours(5)), 5) == [result]


@pytest.mark.parametrize(
    ("lessons", "refused"), [([], True), (["lesson_a"], True), (["lesson_c"], False), (["lesson_a", "lesson_c"], False)]
)
def test_the_same_forecast_can_test_another_lesson(book: sqlite3.Connection, lessons: list[str], refused: bool) -> None:
    forecast(book, lessons=["lesson_a", "lesson_b"])
    try:
        check_new(book, 2, "BTC/USD", None, Decimal(2), 4, Decimal(100), T0, lessons, at_most=9)
    except ForecastRejected:
        assert refused
    else:
        assert not refused


def test_the_relation_of_two_markets_uses_the_hours_that_both_have() -> None:
    eth, btc = series(T0, 60, [10, 20, 30, 40]), series(T0 + timedelta(hours=1), 60, [5, 10, 0])
    assert [(c.start, c.close) for c in relation(eth, btc)] == [(hours(1), 4), (hours(2), 3)]


@pytest.mark.parametrize(
    ("bid", "ask", "last", "message"),
    [
        ("100", "100.1", "100", None),
        ("100", "100.1", "99.6", None),
        ("104.2", "104.5", "100", "outdated"),
        ("92", "92.8", "100", "outdated"),
        ("98", "102", "100", "too few"),
        ("0", "100", "100", "too few"),
    ],
)
def test_a_price_that_nobody_trades_at_is_no_basis(bid: str, ask: str, last: str, message: str | None) -> None:
    ticker = Ticker(Decimal(ask), Decimal(bid), Decimal(last), Decimal(1), Decimal(0))
    if message is None:
        check_price(ticker)
    else:
        with pytest.raises(ForecastRejected, match=message):
            check_price(ticker)
