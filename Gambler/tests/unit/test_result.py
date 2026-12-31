import sqlite3
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, cast

import pytest

from gambler.book import finish_run, latest_prices, save_prices, start_run
from gambler.modes import MODES
from gambler.positions import Order, open_account, open_position
from gambler.result import (
    Bet,
    Bin,
    Score,
    calibration,
    daily_fluctuation,
    lessons_tested,
    max_drawdown,
    random_traders,
    report,
    score,
)
from tests.conftest import T0
from tests.helpers import forecast, pair, ticker

COSTS = 2 * (0.008 + 0.0005)  # of a round trip


def row(price: float, volume: float = 1_000_000) -> dict[str, float]:
    return {"ask": price, "bid": price, "volume_usd": volume}


def simulate(bets: list[Bet], prices: Mapping[int, Mapping[str, Any]], seed: int = 1, count: int = 200) -> list[float]:
    return random_traders(bets, cast(Any, prices), seed=seed, count=count)


def test_a_perfect_and_a_wrong_forecaster() -> None:
    result = score([("t", 1.0, 0.5, True), ("t", 0.0, 0.5, True)])
    assert (result.forecasts, result.agent, result.base_rate) == (2, 0.5, 0.25)


def test_saying_the_base_rate_gives_no_advantage() -> None:
    result = score([("t", 0.3, 0.3, True), ("t", 0.7, 0.7, False)])
    assert result.agent == result.base_rate


def test_without_forecasts_there_is_no_score() -> None:
    assert score([]) == Score(0, 0.0, 0.0)
    assert calibration([]) == []


def test_the_calibration_compares_what_was_said_with_what_came_true() -> None:
    said = [("t", p, 0.5, came_true) for p, came_true in ((0.2, True), (0.3, False), (0.99, True), (0.01, False))]
    assert calibration(said) == [Bin(1, 0.01, 0), Bin(2, 0.25, 0.5), Bin(1, 0.99, 1)]


def test_the_largest_loss_from_a_peak() -> None:
    assert max_drawdown([100, 120, 90, 150, 120]) == pytest.approx(0.25)
    assert max_drawdown([100, 110]) == 0
    assert max_drawdown([100, -50]) == 1.5


def test_the_fluctuation_uses_the_last_value_of_each_day() -> None:
    values = [(T0 + timedelta(hours=h), v) for h, v in ((0, 1), (23, 10_000), (30, 5), (47, 11_000), (60, 10_000))]
    assert daily_fluctuation(values) == pytest.approx(0.141421, abs=1e-5)  # +10 % and -10 %
    assert daily_fluctuation(values[:4]) == 0


def test_random_traders_pay_the_costs_and_cannot_lose_more_than_a_bet() -> None:
    flat = {1: {"A/USD": row(10)}, 2: {"A/USD": row(10)}}
    assert simulate([Bet(1, 2, 1000, 3)], flat) == [pytest.approx(-3000 * COSTS)] * 200
    jump = {1: {"A/USD": row(10)}, 2: {"A/USD": row(20)}}
    assert sorted(set(simulate([Bet(1, 2, 1000, 3)], jump))) == [-1000, pytest.approx(3000 * (1 - COSTS))]


def test_random_traders_are_the_same_for_the_same_seed() -> None:
    prices = {1: {"A/USD": row(10), "B/USD": row(5)}, 2: {"A/USD": row(20), "B/USD": row(5)}}
    bets = [Bet(1, 2, 1000, 1)]
    assert simulate(bets, prices) == simulate(bets, prices)
    assert simulate(bets, prices) != simulate(bets, prices, seed=2)


def test_coins_are_drawn_by_volume_and_a_closed_one_keeps_its_price() -> None:
    prices = {1: {"A/USD": row(10, 900), "B/USD": row(10, 100)}, 2: {"A/USD": row(10.5, 900)}}
    results = simulate([Bet(1, 2, 1000, 1)], prices, count=4000)
    closed = sum(value == pytest.approx(-1000 * COSTS) for value in results)
    assert closed / len(results) == pytest.approx(0.1, abs=0.03)


# ---- the report -------------------------------------------------------------------------------


def add_values(book: sqlite3.Connection, run_id: int, mode: str, total: float, hold: float) -> None:
    book.execute("insert into value values (?, ?, ?, ?, 0.4, 0.3, 0.2)", (run_id, mode, total, hold))


def add_prices(book: sqlite3.Connection, run_id: int, price: float) -> None:
    save_prices(book, run_id, {"BTC/USD": ticker(price, 5e6), "ETH/USD": ticker(price, 5e6), "THIN/USD": ticker(1, 5)})


def add_settled(book: sqlite3.Connection, day: int, came_true: bool | None, **more: Any) -> str:
    made = T0 + timedelta(days=day)
    forecast_id = forecast(book, made, probability=0.9, base_rate=0.5, hours=1, **more)
    price = None if came_true is None else "10"
    book.execute("insert into settlement values (?, 1, 'x', ?, ?)", (forecast_id, price, came_true))
    return forecast_id


def buy(book: sqlite3.Connection, now: datetime = T0, **more: Any) -> None:
    values = {
        "direction": "long", "usd": 1000.0, "leverage": 1, "entry": "market", "entry_level": 0.0, "stop_pct": 0.0,
        "target_pct": 0.0, "trailing_pct": 0.0, "reasoning": "r", **more,
    }  # fmt: skip
    open_position(
        book, 1, MODES["explorative"], forecast(book, now, hours=720), Order(**values), pair=pair(),
        ticker=ticker(10, 5e6), prices=latest_prices(book), standing=lambda _: None, now=now,
    )  # fmt: skip


def lines_of(text: str) -> dict[str, list[str]]:
    return {line.split("  ")[0]: line.split()[1:] for line in text.splitlines()}


def test_before_the_first_run_there_is_nothing(book: sqlite3.Connection) -> None:
    assert report(book, {}) == "no run yet"


def test_a_short_period_proves_nothing(book: sqlite3.Connection) -> None:
    add_prices(book, 1, 10)
    open_account(book, "explorative", latest_prices(book), T0)
    add_values(book, 1, "explorative", 10000, 9950)
    text = report(book, {})
    assert "proves nothing yet" in text and "there are 0 and 0.0" in text
    assert lines_of(text)["explorative"][-3:] == ["0", "-", "-"]
    assert "Forecasts of the agent: 0 settled, 0 void" in text
    assert "Rules tested with new forecasts: 0 (0 confirmed, 0 refuted; chance alone would confirm 0.0 to 0.0)" in text


def test_the_modes_side_by_side(book: sqlite3.Connection) -> None:
    add_prices(book, 1, 10)
    open_account(book, "explorative", latest_prices(book), T0)
    finish_run(book, 1, T0, "done")
    add_values(book, 1, "explorative", 10000, 9950)
    buy(book)
    buy(book, entry="limit", entry_level=5.0)
    buy(book)
    later = T0 + timedelta(days=15)
    second = start_run(book, later, "proven")
    add_prices(book, second, 20)
    open_account(book, "proven", latest_prices(book), later)
    add_values(book, second, "explorative", 12000, 10200)
    add_values(book, second, "proven", 10000, 9950)
    book.execute(
        "update position set status = 'closed', closed_at = '2027-01-15T00:00:00Z', exit_price = 20, pnl = 980, "
        "ended_in = 1 where id = 1"
    )
    book.execute("update account set refills = 1 where mode = 'explorative'")
    text = report(book, {})
    lines = lines_of(text)
    assert lines["explorative"][:8] == ["12,000.00", "+20.00%", "+2.00%", "0.0%", "0.00%", "30%", "1", "100%"]
    assert lines["proven"] == ["10,000.00", "+0.00%", "-0.50%", "0.0%", "0.00%", "30%", "0", "-", "-"]
    assert "explorative lost nearly everything 1 times" in text and "proven lost" not in text
    # the closed bet is over before the price doubles, the open one is not: long and lucky is better than most
    assert 50 <= int(lines["explorative"][8].rstrip("%")) <= 100


def test_forecasts_ideas_and_rules(book: sqlite3.Connection) -> None:
    add_prices(book, 1, 10)
    open_account(book, "explorative", latest_prices(book), T0)
    add_values(book, 1, "explorative", 10000, 9950)
    settled = [add_settled(book, 0, True) for _ in range(15)]
    for result in (False, False, False, False, False, None):
        add_settled(book, 7, result)
    ruled = [add_settled(book, 8, came_true, by_rule=True) for came_true in (True, False, True)]
    for forecast_id, lesson in ((settled[0], "lesson_a"), (ruled[0], "lesson_a"), (ruled[1], "lesson_b")):
        book.execute("insert into evidence(forecast_id, lesson_id) values (?, ?)", (forecast_id, lesson))
    for i, promising in enumerate((1, 0, 0, 0)):
        book.execute("insert into pattern values (?, 1, '{}', 20, 0.6, 0.5, ?, 'x')", (f"pat_{i}", promising))
    book.execute("insert into watch values ('pat_0', 'exp_1', 'lesson_a', 'x', null)")
    book.execute("insert into experiment values ('exp_2', 1, 'q', 'h', 'unusual', null, 'x')")
    book.execute("insert into conclusion values ('exp_2', 1, 'fails', 'no', 'x')")
    second = start_run(book, T0 + timedelta(days=15), "explorative")
    add_prices(book, second, 10)
    add_values(book, second, "explorative", 10000, 9950)
    assert lessons_tested(book) == ["lesson_a", "lesson_b"]
    text = report(book, {"lesson_a": "confirmed", "lesson_b": "refuted"})
    lines = lines_of(text)
    assert "proves nothing" not in text and "(15.0 days)" in text
    assert "20 settled, 1 void" in text
    assert lines["2026-W53"] == ["15", "0.010", "0.250", "+0.240"]
    assert lines["2027-W01"] == ["5", "0.810", "0.250", "-0.560"]
    assert lines["total"] == ["20", "0.210", "0.250", "+0.040"]
    assert "said 90%, came true 75% (20 forecasts)" in text
    assert "Experiments: 2, of these 0 hold and 1 failed so far" in text
    assert lines["trend"] == ["1", "23", "74%", "50%", "0.00"]
    assert lines["unusual"] == ["1", "0", "-", "-", "0.00"]
    assert "reversal" not in text
    assert "Patterns checked against the past: 4, promising: 1 (chance alone: about 0.1)" in text
    assert "Rules tested with new forecasts: 2 (1 confirmed, 1 refuted; chance alone would confirm 0.1 to 0.2)" in text
    assert "Rules watched now: 1; their forecasts: 3 settled, 2 came true" in text
    assert "the memory does not answer" in report(book, {})
