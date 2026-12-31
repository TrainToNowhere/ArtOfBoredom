import sqlite3
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast

import pytest

from gambler.book import finish_run, save_prices, start_run
from gambler.forecasts import make_forecast
from gambler.kraken import Ticker
from gambler.result import Order, Score, daily_fluctuation, max_drawdown, random_traders, report, score
from tests.conftest import T0

ROUND_TRIP = (1 - 0.0005) * (1 - 0.004) / (1 + 0.0005) / (1 + 0.004)  # what buying and selling again leaves


def row(price: float, volume: float = 1_000_000) -> dict[str, float]:
    return {"ask": price, "bid": price, "volume_usd": volume}


def simulate(orders: list[Order], prices: Mapping[int, Mapping[str, Any]], seed: int = 1, count: int = 200) -> Any:
    bids = {market: values["bid"] for run_id in sorted(prices) for market, values in prices[run_id].items()}
    return random_traders(orders, cast(Any, prices), bids, seed=seed, count=count)


def test_a_perfect_and_a_wrong_forecaster() -> None:
    result = score([(1.0, 0.5, True), (0.0, 0.5, True)])
    assert (result.forecasts, result.agent, result.base_rate) == (2, 0.5, 0.25)


def test_saying_the_base_rate_gives_no_advantage() -> None:
    result = score([(0.3, 0.3, True), (0.7, 0.7, False)])
    assert result.agent == result.base_rate


def test_without_forecasts_there_is_no_score() -> None:
    assert score([]) == Score(0, 0.0, 0.0)


def test_the_largest_loss_from_a_peak() -> None:
    assert max_drawdown([100, 120, 90, 150, 120]) == pytest.approx(0.25)
    assert max_drawdown([100, 110]) == 0


def test_the_fluctuation_uses_the_last_value_of_each_day() -> None:
    values = [(T0 + timedelta(hours=h), v) for h, v in ((0, 1.0), (23, 100.0), (30, 5.0), (47, 110.0), (60, 99.0))]
    assert daily_fluctuation(values) == pytest.approx(0.141421, abs=1e-5)  # +10 % and -10 %
    assert daily_fluctuation(values[:4]) == 0


def test_random_traders_pay_the_costs() -> None:
    [first, *_] = simulate([Order(1, 1000)], {1: {"A/USD": row(10)}})
    assert first == pytest.approx(9000 + 1000 / 1.0005 / 1.004)


def test_random_traders_never_spend_more_than_they_have() -> None:
    flat = {n: {"A/USD": row(10), "B/USD": row(5)} for n in range(1, 30)}
    results = simulate([Order(n, 9000) for n in range(1, 30)], flat)
    assert all(10000 * ROUND_TRIP**29 < value < 10000 for value in results)


def test_random_traders_are_the_same_for_the_same_seed() -> None:
    prices = {1: {"A/USD": row(10), "B/USD": row(5)}, 2: {"A/USD": row(20), "B/USD": row(5)}}
    orders = [Order(1, 1000)]
    assert simulate(orders, prices) == simulate(orders, prices)
    assert simulate(orders, prices) != simulate(orders, prices, seed=2)


def test_coins_are_drawn_by_volume_and_a_closed_one_keeps_its_last_price() -> None:
    prices = {1: {"A/USD": row(10, 900), "B/USD": row(10, 100)}, 2: {"A/USD": row(20, 900)}}
    results = simulate([Order(1, 1000)], prices, count=2000)
    assert sum(value > 10000 for value in results) / len(results) == pytest.approx(0.9, abs=0.03)
    assert min(results) == pytest.approx(9000 + 1000 / 1.0005 / 1.004)


def add_run(book: sqlite3.Connection, run_id: int, agent: float, hold: float) -> None:
    book.execute("insert into value values (?, 'agent', ?, 0.4, 0.2)", (run_id, agent))
    book.execute("insert into value values (?, 'hold', ?, 0.5, 0)", (run_id, hold))
    price = Decimal(10)
    save_prices(book, run_id, {"BTC/USD": Ticker(price, price, price, Decimal(1000), Decimal(0))})


def add_settled(book: sqlite3.Connection, day: int, came_true: bool | None) -> str:
    made = T0 + timedelta(days=day)
    forecast_id = make_forecast(
        book, 1, "BTC/USD", Decimal(2), 1, 0.9, "r", [], price=Decimal(10), base_rate=0.5, now=made
    )
    price = None if came_true is None else "10"
    book.execute("insert into settlement values (?, 1, 'x', ?, ?)", (forecast_id, price, came_true))
    return forecast_id


def test_before_the_first_run_there_is_nothing(book: sqlite3.Connection) -> None:
    assert report(book) == "no run yet"


def test_a_short_period_proves_nothing(book: sqlite3.Connection) -> None:
    add_run(book, 1, 10100, 9950)
    text = report(book)
    assert "proves nothing yet" in text and "there are 0 and 0.0" in text
    assert "Chance: no trade whose result is known yet" in text
    assert text.endswith("Forecasts: 0 settled, 0 void (Brier score, lower is better)")


def test_the_whole_comparison(book: sqlite3.Connection) -> None:
    add_run(book, 1, 10000, 9950)
    finish_run(book, 1, T0, "done")
    first = [add_settled(book, 0, True) for _ in range(15)][0]
    for result in (False, False, False, False, False, None):
        add_settled(book, 7, result)
    book.execute(
        "insert into trade(run_id, forecast_id, market, side, usd, volume, reasoning, placed_at, status, fill_id) "
        "values (1, ?, 'BTC/USD', 'buy', '1000', '1', 'r', 't', 'filled', 'P1')",
        (first,),
    )
    assert "no trade whose result is known yet" in report(book)  # the agent's value is from before its order
    add_run(book, start_run(book, T0 + timedelta(days=15)), 9900, 10200)
    text = report(book)
    lines = {line.split("  ")[0]: line.split()[-4:] for line in text.splitlines()}
    lines["coins"] = next(line for line in text.splitlines() if line.startswith("coins")).split()
    assert "proves nothing" not in text
    assert "(15.0 days)" in text
    assert lines["value in USD"][-2:] == ["9,900.00", "10,200.00"]
    assert lines["change"][-2:] == ["-1.00%", "+2.00%"]
    assert lines["largest loss from a peak"][-2:] == ["1.00%", "0.50%"]
    assert lines["largest position (mean)"][-2:] == ["40%", "50%"]
    assert lines["coins"][-2:] == ["20%", "0%"]
    assert "beats 0% of 1,000 random traders" in text and "(1 orders;" in text
    assert "20 settled, 1 void" in text
    assert lines["2026-W53"] == ["15", "0.010", "0.250", "+0.240"]
    assert lines["2027-W01"] == ["5", "0.810", "0.250", "-0.560"]
    assert lines["total"] == ["20", "0.210", "0.250", "+0.040"]
