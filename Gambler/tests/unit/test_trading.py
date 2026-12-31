import sqlite3
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from gambler.book import start_run
from gambler.forecasts import make_forecast
from gambler.kraken import Fill, KrakenError, Pair, Side, Ticker
from gambler.trading import (
    FEE,
    SLIPPAGE,
    OrderRejected,
    place_order,
    portfolio_value,
    recover_pending,
    set_up_portfolios,
)
from tests.conftest import T0

BTC = Pair("BTC/USD", "BTC", Decimal("0.00006"), Decimal("0.5"), 8, True)
PRICE = Ticker(Decimal(50010), Decimal(50000), Decimal(50005), Decimal(1_000_000), Decimal(1))


class FakeExchange:
    """Paper trading of ``kraken``, with the same prices, fees and refusals; ``fail`` breaks the next order."""

    def __init__(self, **balances: str) -> None:
        self.balances = {"agent": {coin: Decimal(amount) for coin, amount in balances.items()}}
        self.history: list[Fill] = []
        self.fail: tuple[str, bool, bool] | None = None  # message, sent, carried out
        self.existing: set[str] = set()

    def create_workspace(self, name: str, capital: Decimal, fee: Decimal, slippage: Decimal) -> None:
        if name in self.existing:
            raise KrakenError(f"Validation error: Workspace '{name}' already exists.")
        self.existing.add(name)
        self.balances[name] = {"USD": capital}

    def tickers(self, names: list[str]) -> dict[str, Ticker]:
        return dict.fromkeys(names, PRICE)

    def balance(self, workspace: str) -> dict[str, Decimal]:
        return dict(self.balances[workspace])

    def fills(self, workspace: str) -> list[Fill]:
        return list(self.history)

    def paper(self, workspace: str, side: Side, name: str, volume: Decimal) -> Fill:
        fail, self.fail = self.fail, None
        if fail is not None and not fail[2]:
            raise KrakenError(fail[0], sent=fail[1])
        base, held = name.split("/")[0], self.balances[workspace]
        price = PRICE.ask * (1 + SLIPPAGE) if side == "buy" else PRICE.bid * (1 - SLIPPAGE)
        fee = price * volume * FEE
        if side == "buy":
            assert held["USD"] >= price * volume + fee
            held["USD"] -= price * volume + fee
            held[base] = held.get(base, Decimal(0)) + volume
        else:
            assert held[base] >= volume
            held[base] -= volume
            held["USD"] += price * volume - fee
        fill = Fill(f"PAPER-{len(self.history):05}", name.replace("/", ""), side, volume, price, fee)
        self.history.append(fill)
        if fail is not None:
            raise KrakenError(fail[0], sent=fail[1])
        return fill


def new_forecast(book: sqlite3.Connection, run_id: int = 1, market: str = "BTC/USD") -> str:
    return make_forecast(book, run_id, market, Decimal(1), 4, 0.6, "why", [], price=PRICE.last, base_rate=0.3, now=T0)


def order(book: sqlite3.Connection, exchange: FakeExchange, side: Side = "buy", usd: str = "1000", **more: Any) -> Fill:
    values: dict[str, Any] = {"forecast_id": None, "reasoning": "why", "pair": BTC, **more}
    values["forecast_id"] = values["forecast_id"] or new_forecast(book)
    return place_order(book, exchange, 1, side=side, usd=Decimal(usd), ticker=PRICE, now=T0, **values)


def statuses(book: sqlite3.Connection) -> list[str]:
    return [row[0] for row in book.execute("select status from trade order by id")]


def test_a_purchase_costs_what_was_asked_for_including_fees(book: sqlite3.Connection) -> None:
    exchange = FakeExchange(USD="10000")
    fill = order(book, exchange, usd="1000")
    spent = 10000 - exchange.balances["agent"]["USD"]
    assert Decimal("999.99") < spent <= 1000
    row = book.execute("select * from trade").fetchone()
    assert (row["status"], row["fill_id"], row["volume"]) == ("filled", fill.id, f"{fill.volume:f}")


def test_the_whole_balance_can_be_spent(book: sqlite3.Connection) -> None:
    exchange = FakeExchange(USD="5000")
    order(book, exchange, usd="5000")
    assert 0 <= exchange.balances["agent"]["USD"] < Decimal("0.01")


def test_part_of_a_position_is_sold_by_its_value(book: sqlite3.Connection) -> None:
    exchange = FakeExchange(USD="0", BTC="0.1")
    assert order(book, exchange, "sell", "1000").volume == Decimal("0.02")


@pytest.mark.parametrize("usd", ["4960", "5000", "5049"])
def test_selling_nearly_everything_leaves_no_rest(book: sqlite3.Connection, usd: str) -> None:
    exchange = FakeExchange(USD="0", BTC="0.1")
    order(book, exchange, "sell", usd)
    assert exchange.balances["agent"]["BTC"] == 0


@pytest.mark.parametrize(
    ("side", "usd", "more", "message"),
    [
        ("buy", "9.99", {}, "at least 10"),
        ("buy", "10000.01", {}, "at most 10000"),
        ("buy", "6000", {}, "hold 5000"),
        ("buy", "NaN", {}, "usd"),
        ("sell", "2000", {}, "hold 1000"),
        ("buy", "100", {"reasoning": " "}, "reasoning"),
        ("buy", "100", {"forecast_id": "fc_unknown"}, "forecast"),
        ("buy", "100", {"pair": Pair("BTC/USD", "BTC", Decimal(1), Decimal(1), 8, True)}, "too thin"),
    ],
)
def test_refused_orders_never_reach_the_exchange(
    book: sqlite3.Connection, side: Side, usd: str, more: dict[str, Any], message: str
) -> None:
    exchange = FakeExchange(USD="5000", BTC="0.02")
    with pytest.raises(OrderRejected, match=message):
        order(book, exchange, side, usd, **more)
    assert exchange.history == []
    assert statuses(book) == []


def test_a_forecast_of_another_run_or_market_does_not_allow_an_order(book: sqlite3.Connection) -> None:
    exchange = FakeExchange(USD="5000")
    old = new_forecast(book)
    other_market = new_forecast(book, market="ETH/USD")
    run_id = start_run(book, T0 + timedelta(minutes=30))
    for forecast_id in (old, other_market):
        with pytest.raises(OrderRejected, match="forecast"):
            place_order(
                book, exchange, run_id, pair=BTC, side="buy", usd=Decimal(100), forecast_id=forecast_id,
                reasoning="why", ticker=PRICE, now=T0,
            )  # fmt: skip


def test_a_refusal_of_the_exchange_is_recorded_as_failed(book: sqlite3.Connection) -> None:
    exchange = FakeExchange(USD="5000")
    exchange.fail = ("Insufficient USD balance", False, False)
    with pytest.raises(OrderRejected, match="Insufficient"):
        order(book, exchange)
    assert statuses(book) == ["failed"]


@pytest.mark.parametrize(("carried_out", "status"), [(True, "filled"), (False, "failed")])
def test_an_order_without_an_answer_is_looked_up_once(book: sqlite3.Connection, carried_out: bool, status: str) -> None:
    exchange = FakeExchange(USD="5000")
    order(book, exchange, usd="1000")
    exchange.fail = ("no answer", True, carried_out)
    with pytest.raises(OrderRejected, match="not known"):
        order(book, exchange, usd="1000")
    with pytest.raises(OrderRejected, match="earlier order"):
        order(book, exchange, usd="1000")
    assert statuses(book) == ["filled", "pending"]
    recover_pending(book, exchange)
    recover_pending(book, exchange)
    assert statuses(book) == ["filled", status]


def test_both_portfolios_are_set_up_once(book: sqlite3.Connection) -> None:
    exchange = FakeExchange()
    assert set_up_portfolios(exchange)
    before = {name: dict(held) for name, held in exchange.balances.items()}
    assert not set_up_portfolios(exchange)
    assert exchange.balances == before
    assert before["agent"] == {"USD": 10000}
    assert before["hold"]["USD"] < Decimal("0.01")
    assert before["hold"]["BTC"] == before["hold"]["ETH"] > 0


def test_an_interrupted_set_up_is_completed(book: sqlite3.Connection) -> None:
    exchange = FakeExchange()
    exchange.fail = ("no answer", True, True)
    with pytest.raises(KrakenError):
        set_up_portfolios(exchange)
    assert set_up_portfolios(exchange)
    assert exchange.balances["hold"]["BTC"] == exchange.balances["hold"]["ETH"]


def test_another_failure_while_setting_up_is_not_hidden() -> None:
    class Broken(FakeExchange):
        def create_workspace(self, name: str, capital: Decimal, fee: Decimal, slippage: Decimal) -> None:
            raise KrakenError("disk full")

    with pytest.raises(KrakenError, match="disk full"):
        set_up_portfolios(Broken())


def test_the_value_of_a_portfolio_and_its_risk() -> None:
    bids = {"BTC/USD": 100.0, "PEPE/USD": 0.5}
    value = portfolio_value({"USD": Decimal(50), "BTC": Decimal(1), "PEPE": Decimal(100)}, bids)
    assert (value.total, value.largest_share, value.other_share) == (200.0, 0.5, 0.25)
    empty = portfolio_value({"USD": Decimal(0)}, bids)
    assert (empty.total, empty.largest_share, empty.other_share) == (0, 0, 0)
    assert portfolio_value({"USD": Decimal(5), "GONE": Decimal(3)}, bids).total == 5
