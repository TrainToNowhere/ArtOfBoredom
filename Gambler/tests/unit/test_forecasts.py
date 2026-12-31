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
    history_interval,
    make_forecast,
    mark_offered,
    next_evidence,
    settle_due,
    unreported,
)
from gambler.kraken import Candle, Interval, KrakenError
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
    values: dict[str, Any] = {"probability": 0.6, "reasoning": "why", "lessons": ["lesson_a"], "base_rate": 0.3}
    return make_forecast(
        book, 1, market, Decimal(move), hours_, price=Decimal(100), now=hours(at), **{**values, **more}
    )


def test_overlapping_forecasts_give_a_lesson_one_piece_of_evidence(book: sqlite3.Connection) -> None:
    a = forecast(book, at=0)
    forecast(book, at=1, market="ETH/USD")  # overlaps the first one, in another market
    c = forecast(book, at=5)
    settle_due(book, Prices(hours(10)), 1, hours(10))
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

    settle_due(book, EthFails(hours(10)), 1, hours(10))
    settle_due(book, Prices(hours(11)), 1, hours(11))
    assert {row[0] for row in book.execute("select forecast_id from evidence")} == {a, c}


def test_the_agent_is_asked_for_one_report_per_lesson_the_oldest_first(book: sqlite3.Connection) -> None:
    a = forecast(book, at=0, move="-1", lessons=["lesson_a", "lesson_b"])
    c = forecast(book, at=5)
    settle_due(book, Prices(hours(10), lambda _: 105), 1, hours(10))
    nothing = next_evidence(book, lambda _: set())
    assert nothing == [
        Evidence("lesson_a", a, "2027-01-01T00:00:00Z", "contradicts"),
        Evidence("lesson_b", a, "2027-01-01T00:00:00Z", "contradicts"),
    ]
    after_the_first = next_evidence(book, lambda _: {T0})
    assert after_the_first == [Evidence("lesson_a", c, "2027-01-01T05:00:00Z", "supports")]


def test_evidence_the_memory_never_takes_does_not_block_a_lesson_forever(book: sqlite3.Connection) -> None:
    a, c = forecast(book, at=0), forecast(book, at=5)
    settle_due(book, Prices(hours(10)), 1, hours(10))
    for _ in range(3):
        offered = next_evidence(book, lambda _: set())
        assert [e.forecast_id for e in offered] == [a]
        mark_offered(book, offered)
    assert [e.forecast_id for e in next_evidence(book, lambda _: set())] == [c]
    assert [e.forecast_id for e in unreported(book, lambda _: set())] == [a, c]


def test_evidence_for_a_lesson_the_memory_does_not_know_is_not_offered(book: sqlite3.Connection) -> None:
    forecast(book)
    settle_due(book, Prices(hours(5)), 1, hours(5))
    assert next_evidence(book, lambda _: None) == []
    assert len(unreported(book, lambda _: None)) == 1


def test_a_lesson_named_twice_counts_once(book: sqlite3.Connection) -> None:
    forecast(book, lessons=["lesson_a", "lesson_a"])
    settle_due(book, Prices(hours(5)), 1, hours(5))
    assert len(next_evidence(book, lambda _: set())) == 1


def test_the_price_at_the_due_time_decides_not_that_of_the_settling_run(book: sqlite3.Connection) -> None:
    forecast(book, hours_=4)
    prices = Prices(hours(13), lambda end: 103 if end <= hours(4) else 50)
    [settled] = settle_due(book, prices, 1, hours(13))
    assert (settled.price, settled.came_true) == (Decimal(103), True)
    assert settle_due(book, prices, 1, hours(13)) == []


def test_older_due_times_use_hourly_candles(book: sqlite3.Connection) -> None:
    forecast(book, hours_=4)
    prices = Prices(hours(40), lambda end: 103 if end <= hours(4) else 50)
    [settled] = settle_due(book, prices, 1, hours(40))
    assert settled.came_true
    assert prices.asked == [("BTC/USD", 1), ("BTC/USD", 60)]


def test_nothing_is_settled_before_it_is_due(book: sqlite3.Connection) -> None:
    forecast(book, hours_=4)
    assert settle_due(book, Prices(hours(3.9)), 1, hours(3.9)) == []


@pytest.mark.parametrize(
    ("move", "price", "came_true"),
    [("2", "102", True), ("2", "101.99", False), ("-2", "98", True), ("-2", "98.01", False), ("0.1", "100.1", True)],
)
def test_the_limit_itself_counts(book: sqlite3.Connection, move: str, price: str, came_true: bool) -> None:
    forecast(book, move=move)
    [settled] = settle_due(book, Prices(hours(5), lambda _: price), 1, hours(5))
    assert settled.came_true is came_true


def test_a_forecast_without_a_price_is_void_and_blocks_nothing(book: sqlite3.Connection) -> None:
    forecast(book, hours_=1)
    later = 24 * 40
    c = forecast(book, at=later)
    settled = settle_due(book, Prices(hours(later + 5)), 1, hours(later + 5))
    assert [s.came_true for s in settled] == [None, False]
    assert [e.forecast_id for e in next_evidence(book, lambda _: set())] == [c]


def test_a_market_that_stopped_before_the_due_time_makes_the_forecast_void(book: sqlite3.Connection) -> None:
    forecast(book, hours_=4)
    [settled] = settle_due(book, Prices(hours(2)), 1, hours(5))
    assert settled.came_true is None


@pytest.mark.parametrize(("message", "settled"), [("EQuery:Unknown asset pair", 1), ("no answer", 0)])
def test_a_delisted_market_is_void_but_a_failing_kraken_is_asked_again(
    book: sqlite3.Connection, message: str, settled: int
) -> None:
    class Failing:
        def candles(self, name: str, interval: Interval) -> list[Candle]:
            raise KrakenError(message)

    forecast(book)
    assert len(settle_due(book, Failing(), 1, hours(5))) == settled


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
        {"lessons": ["ans_1"]},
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


def test_a_new_coin_has_too_little_history() -> None:
    with pytest.raises(ForecastRejected, match="history"):
        base_rate(series(T0, 60, [100] * 20), Decimal(1), 1)


def test_the_stored_forecast_is_complete(book: sqlite3.Connection) -> None:
    forecast_id = forecast(book, move="-1.5")
    row = dict(book.execute("select * from forecast").fetchone())
    assert json.loads(json.dumps(row)) == {
        "id": forecast_id,
        "run_id": 1,
        "market": "BTC/USD",
        "move_pct": "-1.5",
        "hours": 4,
        "probability": 0.6,
        "base_rate": 0.3,
        "price": "100",
        "made_at": "2027-01-01T00:00:00Z",
        "due_at": "2027-01-01T04:00:00Z",
        "reasoning": "why",
    }
