import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from gambler.forecasts import ForecastRejected
from gambler.history import History
from gambler.kraken import KrakenError, Ticker
from gambler.modes import MODES, Mode
from gambler.positions import (
    CAPITAL,
    Order,
    OrderRejected,
    Position,
    account,
    advance_all,
    close_position,
    equity,
    load,
    open_account,
    open_position,
    opened,
    opened_usd,
    paid,
    play,
    refill,
    traded_usd,
)
from tests.conftest import T0
from tests.helpers import PRICE, PRICES, FakeKraken, candle, forecast, pair

MINUTE = timedelta(minutes=1)
FREE: dict[str, Any] = {"maker": 0.0, "taker": 0.0, "half_spread": 0.0}
SLIP = 0.0005


def waiting(**more: Any) -> Position:
    values: dict[str, Any] = {
        "id": 1, "mode": "explorative", "market": "ETH/USD", "direction": "long", "leverage": 1, "usd": 1000.0,
        "entry": "limit", "entry_level": 100.0, "stop_pct": None, "target_pct": None, "trailing_pct": None,
        "closes_at": T0 + timedelta(hours=9), "checked_until": T0, "status": "waiting", **FREE, **more,
    }  # fmt: skip
    return Position(**values)


def running(**more: Any) -> Position:
    """Opened at 100 without costs."""
    return opened(waiting(entry="market", entry_level=None, **more), 100.0, T0)


def after(position: Position, *candles: tuple[float, float, float, float], length: timedelta = MINUTE) -> Position:
    """What became of it; a candle is open, high, low, close."""
    return play(position, [candle(T0 + length * i, *prices) for i, prices in enumerate(candles)], length)


# ---- what a position is worth -----------------------------------------------------------------


def test_costs_come_out_of_the_money_that_was_put_in() -> None:
    position = opened(waiting(leverage=2, taker=0.008), 100.0, T0)
    size = 2000 / (1 + (0.008 + 0.0004) * 2)
    assert position.size == pytest.approx(size)
    assert position.usd - position.entry_costs == pytest.approx(size / 2)  # backs half of the size


@pytest.mark.parametrize(
    ("direction", "leverage", "price", "gain"),
    [("long", 1, 110, 0.1), ("short", 1, 110, -0.1), ("long", 3, 110, 0.1), ("short", 3, 90, 0.1)],
)
def test_leverage_multiplies_and_short_earns_from_falling_prices(
    direction: str, leverage: int, price: float, gain: float
) -> None:
    position = running(direction=direction, leverage=leverage)
    assert position.size == pytest.approx(1000 * leverage, rel=0.002)  # less the costs of borrowing
    assert equity(position, price, T0) == pytest.approx(1000 - position.entry_costs + gain * position.size)


def test_borrowing_costs_every_four_hours() -> None:
    margined, own = running(leverage=2), running()
    for hours, periods in ((3.9, 0), (4, 1), (9, 2)):
        at = T0 + timedelta(hours=hours)
        assert equity(margined, 100, T0) - equity(margined, 100, at) == pytest.approx(periods * margined.size * 0.0004)
        assert equity(own, 100, at) == 1000


@pytest.mark.parametrize("more", [{"direction": "short"}, {"leverage": 2}])
def test_borrowing_costs_nothing_before_the_opening(more: dict[str, Any]) -> None:
    """The report uses the start of the last run, and the agent opens positions after it."""
    position = running(**more)
    assert position.margined
    for early in (timedelta(minutes=2), timedelta(hours=9)):
        assert equity(position, 100, T0 - early) == equity(position, 100, T0)
        assert paid(position, T0 - early) == paid(position, T0)


def test_a_waiting_order_is_worth_its_money() -> None:
    assert equity(waiting(), 50, T0) == 1000


def test_without_a_trade_nothing_is_filled_and_no_stop_is_reached() -> None:
    """Such a candle repeats the last price, which can be outside of what is asked and bid now."""
    quiet = candle(T0, 90, 90, 90, 90, volume=0)
    for position in (waiting(), running(stop_pct=5.0)):
        assert play(position, [quiet], MINUTE) == replace(position, checked_until=T0 + MINUTE)


# ---- entries ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entry", "direction", "low", "high", "filled"),
    [
        ("limit", "long", 100, 105, False),  # touched, but others may have been first
        ("limit", "long", 99.9, 105, True),
        ("limit", "short", 95, 100, False),
        ("limit", "short", 95, 100.1, True),
        ("stop", "long", 95, 99.9, False),
        ("stop", "long", 95, 100, True),
        ("stop", "short", 100.1, 105, False),
        ("stop", "short", 100, 105, True),
    ],
)
def test_when_an_order_is_filled(entry: str, direction: str, low: float, high: float, filled: bool) -> None:
    first = high if (entry == "limit") == (direction == "long") else low
    position = after(waiting(entry=entry, direction=direction), (first, high, low, first))
    assert position.status == ("open" if filled else "waiting")


def test_a_limit_order_pays_the_lower_fee_and_a_stop_order_slippage() -> None:
    costs = {"maker": 0.004, "taker": 0.008, "half_spread": 0.001}
    limit = after(waiting(**costs), (101, 101, 99, 101))
    assert (limit.entry_price, limit.entry_costs / limit.size) == (100, pytest.approx(0.004))
    stop = after(waiting(entry="stop", **costs), (99, 101, 99, 101))
    assert (stop.entry_price, stop.entry_costs / stop.size) == (pytest.approx(100.15), pytest.approx(0.008))


def test_a_price_that_jumps_over_a_stop_order_opens_after_the_jump() -> None:
    assert after(waiting(entry="stop"), (104, 105, 103, 104)).price == pytest.approx(104 * (1 + SLIP))
    falling = after(waiting(entry="stop", direction="short"), (96, 97, 95, 96))
    assert falling.price == pytest.approx(96 * (1 - SLIP))


def test_in_the_candle_of_the_opening_a_stop_counts_but_a_target_does_not() -> None:
    wide = (101, 110, 90, 101)
    assert after(waiting(stop_pct=5), wide).exit_reason == "stop"
    position = after(waiting(target_pct=5), wide)
    assert position.status == "open"
    assert after(position, (106, 106, 104, 105)).exit_reason == "target"


# ---- exits ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("direction", "prices", "reason", "exit_price"),
    [
        ("long", (100, 101, 95, 100), "stop", 95 * (1 - SLIP)),
        ("long", (100, 110.1, 99, 100), "target", 110),
        ("long", (100, 110, 99, 100), None, None),  # touched only
        ("long", (100, 111, 95, 100), "stop", 95 * (1 - SLIP)),  # both: the worse one
        ("long", (90, 91, 89, 90), "stop", 90 * (1 - SLIP)),  # jumped over the stop
        ("short", (100, 105, 99, 100), "stop", 105 * (1 + SLIP)),
        ("short", (100, 101, 89.9, 100), "target", 90),
        ("short", (110, 111, 109, 110), "stop", 110 * (1 + SLIP)),
    ],
)
def test_stop_and_target(
    direction: str, prices: tuple[float, float, float, float], reason: str | None, exit_price: float | None
) -> None:
    position = after(running(direction=direction, stop_pct=5, target_pct=10), prices)
    assert (position.exit_reason, position.exit_price) == (
        reason, None if exit_price is None else pytest.approx(exit_price)
    )  # fmt: skip


def test_a_trailing_stop_follows_the_best_price_of_earlier_candles() -> None:
    position = after(running(trailing_pct=5), (100, 120, 100, 119))
    assert (position.status, position.peak) == ("open", 120)  # the low of the same candle may have come first
    position = after(position, (119, 119, 114, 115))
    assert (position.exit_reason, position.exit_price) == ("trailing stop", pytest.approx(114 * (1 - SLIP)))
    short = after(running(direction="short", trailing_pct=5), (100, 100, 80, 81), (81, 84, 80, 84))
    assert (short.exit_reason, short.exit_price) == ("trailing stop", pytest.approx(84 * (1 + SLIP)))


def test_a_trailing_stop_is_reached_if_the_candle_closes_beyond_it() -> None:
    """The close is after the best price for sure, unlike the low."""
    long = after(running(trailing_pct=2), (100, 110, 99, 105))
    assert (long.exit_reason, long.exit_price) == ("trailing stop", pytest.approx(110 * 0.98 * (1 - SLIP)))
    short = after(running(direction="short", trailing_pct=2), (100, 101, 90, 95))
    assert (short.exit_reason, short.exit_price) == ("trailing stop", pytest.approx(90 * 1.02 * (1 + SLIP)))


@pytest.mark.parametrize(("direction", "jump"), [("long", 90), ("short", 110)])
def test_a_price_that_jumps_over_a_limit_order_and_its_stop_ends_after_the_jump(direction: str, jump: int) -> None:
    position = after(waiting(direction=direction, stop_pct=5.0), (jump, jump, jump, jump))
    assert (position.price, position.exit_reason) == (100, "stop")
    assert position.exit_price == pytest.approx(jump * (1 - position.sign * SLIP))


def test_a_breakout_that_falls_back_in_the_same_candle_ends_at_its_stop() -> None:
    """The price was below before it rose to the order, so the opening of the candle says nothing about the exit."""
    position = after(waiting(entry="stop", stop_pct=5.0), (90, 101, 90, 92))
    assert position.exit_price == pytest.approx(position.price * 0.95 * (1 - SLIP))


def test_a_trailing_stop_does_not_know_what_was_before_the_opening() -> None:
    order = waiting(trailing_pct=5.0)
    assert after(order, (110, 110, 99, 101)).peak == 101
    assert after(order, (110, 110, 99, 101), (101, 101, 97, 100)).status == "open"
    short = waiting(trailing_pct=5.0, direction="short")
    assert after(short, (90, 101, 90, 99)).peak == 99


@pytest.mark.parametrize(
    ("more", "candles", "fees"),
    [
        ({}, [], 8), ({"entry": "limit"}, [(100, 100, 99, 100)], 4),
        ({"target_pct": 1.0}, [(100, 102, 100, 102)], 8 + 4.04), ({"stop_pct": 1.0}, [(100, 100, 98, 98)], 8 + 7.92),
    ],
)  # fmt: skip
def test_what_a_position_paid_depends_on_how_it_was_opened_and_closed(
    more: dict[str, Any], candles: list[tuple[float, float, float, float]], fees: float
) -> None:
    costs = {"maker": 0.004, "taker": 0.008, **more}
    position = after(waiting(**costs) if "entry" in more else running(**costs), *candles)
    assert paid(position, T0 + timedelta(hours=1)) == pytest.approx(fees, rel=0.02)


@pytest.mark.parametrize(("direction", "leverage", "dies_at"), [("long", 5, 88), ("short", 5, 112), ("short", 1, 160)])
def test_with_borrowed_money_a_position_dies_when_40_percent_are_left(
    direction: str, leverage: int, dies_at: float
) -> None:
    for price, dead in ((dies_at * 1.002, direction == "short"), (dies_at * 0.998, direction == "long")):
        position = after(running(direction=direction, leverage=leverage), (100, max(100, price), min(100, price), 100))
        assert (position.exit_reason == "liquidation") is dead


def test_the_stop_that_is_nearer_comes_first() -> None:
    assert after(running(leverage=5, stop_pct=5), (100, 100, 50, 60)).exit_reason == "stop"
    assert after(running(leverage=5, stop_pct=50), (100, 100, 50, 60)).exit_reason == "liquidation"


def test_own_money_survives_every_fall_and_a_jump_can_cost_more_than_the_money() -> None:
    assert after(running(), (100, 100, 1, 1)).status == "open"
    crashed = after(running(leverage=5), (50, 50, 50, 50))
    assert crashed.pnl is not None and crashed.pnl < -1000


def test_playing_stops_with_the_end_and_remembers_how_far_it_came() -> None:
    position = after(running(stop_pct=5), (100, 100, 100, 100), (100, 100, 90, 90), (90, 200, 90, 200))
    assert position.closed_at == position.checked_until == T0 + 2 * MINUTE


# ---- the book ---------------------------------------------------------------------------------


@pytest.fixture
def desk(book: sqlite3.Connection) -> sqlite3.Connection:
    """A book with the account of every mode."""
    for mode in MODES:
        assert open_account(book, mode, PRICES, T0)
    return book


def place(
    book: sqlite3.Connection, *, mode: Mode = MODES["explorative"], market: str = "BTC/USD", now: datetime = T0,
    forecast_id: str | None = None, quote: Ticker = PRICE, limits: Any = None, standing: Any = lambda _: "open",
    **more: Any,
) -> Position:  # fmt: skip
    values: dict[str, Any] = {
        "direction": "long", "usd": 1000.0, "leverage": 1, "entry": "market", "entry_level": 0.0, "stop_pct": 0.0,
        "target_pct": 0.0, "trailing_pct": 0.0, "reasoning": "why", **more,
    }  # fmt: skip
    return open_position(
        book, 1, mode, forecast_id or forecast(book, now, market=market), Order(**values),
        pair=limits or pair(market), ticker=quote, prices=PRICES, standing=standing, now=now,
    )  # fmt: skip


def test_buy_and_hold_buys_half_and_half_with_costs(desk: sqlite3.Connection) -> None:
    row = desk.execute("select hold_btc, hold_eth from account").fetchone()
    first, second = 5000 / 1.008 / (50010 * 1.0005), 5000 / 1.006 / (50010 * 1.0005)
    assert tuple(row) == (pytest.approx(first), pytest.approx(second))
    assert not open_account(desk, "proven", PRICES, T0)


def test_an_account_knows_its_cash_and_its_worth(desk: sqlite3.Connection) -> None:
    place(desk)
    place(desk, market="ETH/USD", entry="limit", entry_level=40000.0, usd=500.0, leverage=3)
    state = account(desk, "explorative", PRICES, T0)
    assert state.cash == 8500
    assert state.in_coins == {"BTC/USD": 1000, "ETH/USD": 500}
    assert state.exposure == pytest.approx(1000 / 1.008 / (50010 * 1.0005) * 50000)
    assert state.total == state.net == pytest.approx(CAPITAL - 1000 + state.exposure)
    assert account(desk, "proven", PRICES, T0).total == CAPITAL
    assert opened_usd(desk, "explorative", "ETH/USD", T0) == 1500
    day_later = T0 + timedelta(hours=25)
    assert opened_usd(desk, "explorative", "ETH/USD", day_later) == 1500  # both can still be filled
    desk.execute("update position set status = 'cancelled', pnl = 0, ended_in = 1 where status = 'waiting'")
    assert opened_usd(desk, "explorative", "ETH/USD", day_later) == 0


def test_an_order_that_waited_counts_from_its_opening_for_the_limit_of_the_market(desk: sqlite3.Connection) -> None:
    order = place(desk, entry="limit", entry_level=40000.0)
    later_on = T0 + timedelta(hours=25)
    assert opened_usd(desk, "explorative", "BTC/USD", later_on) == 1000  # it can still be filled at any time
    desk.execute(
        "update position set status = 'open', entry_price = 40000, opened_at = '2027-01-02T00:30:00Z' where id = ?",
        (order.id,),
    )
    assert opened_usd(desk, "explorative", "BTC/USD", later_on) == 1000
    assert opened_usd(desk, "explorative", "BTC/USD", later_on + timedelta(days=1)) == 0


def test_without_a_price_the_opening_counts(desk: sqlite3.Connection) -> None:
    position = place(desk)
    assert account(desk, "explorative", {}, T0).total == pytest.approx(CAPITAL - position.entry_costs)


def test_more_volume_makes_the_next_position_cheaper(desk: sqlite3.Connection) -> None:
    assert place(desk, usd=3000.0).taker == 0.008
    assert place(desk, market="ETH/USD").taker == 0.006
    assert place(desk, market="ETH/USD", now=T0 + timedelta(days=31)).taker == 0.008
    assert traded_usd(desk, "proven", T0) == 0


@pytest.mark.parametrize(
    ("wrong", "message"),
    [
        ({"reasoning": " "}, "reasoning"),
        ({"usd": float("nan")}, "must be numbers"),
        ({"stop_pct": -1.0}, "must be numbers"),
        ({"stop_pct": 100.0}, "cannot fall"),
        ({"direction": "short", "target_pct": 100.0}, "cannot fall"),
        ({"leverage": 11}, "1 to 10"),
        ({"leverage": 0}, "1 to 10"),
        ({"direction": "short", "limits": pair(max_short=0)}, "cannot be sold short"),
        ({"entry": "limit", "entry_level": 50000.0}, "better price"),
        ({"entry": "limit", "entry_level": 0.0}, "better price"),
        ({"entry": "limit", "entry_level": 50010.0, "direction": "short"}, "better price"),
        ({"entry": "stop", "entry_level": 50010.0}, "better price"),
        ({"entry": "stop", "entry_level": 50000.0, "direction": "short"}, "better price"),
        ({"usd": 10_001.0}, "10000.00 USD in cash"),
        ({"usd": 5.0}, "10.00 to 10000.00"),
        ({"usd": 5001.0, "leverage": 2}, "10.00 to 10000.00"),
        ({"quote": Ticker(PRICE.ask, PRICE.bid, PRICE.last, Decimal(100), Decimal(0))}, "too thin"),
        ({"market": "ETH/USD", "forecast_id": "fc_btc"}, "needs a forecast"),
    ],
)
def test_impossible_orders_are_refused(desk: sqlite3.Connection, wrong: dict[str, Any], message: str) -> None:
    if "forecast_id" in wrong:
        wrong = {**wrong, "forecast_id": forecast(desk, T0)}
    with pytest.raises(OrderRejected, match=message):
        place(desk, **wrong)
    assert load(desk) == []


def test_nobody_opens_a_position_at_an_outdated_price(desk: sqlite3.Connection) -> None:
    with pytest.raises(ForecastRejected, match="outdated"):
        place(desk, quote=replace(PRICE, last=Decimal(40000)))


def test_a_position_needs_a_forecast_that_is_still_open(desk: sqlite3.Connection) -> None:
    forecast_id = forecast(desk, T0, hours=1)
    with pytest.raises(OrderRejected, match="not due yet"):
        place(desk, forecast_id=forecast_id, now=T0 + timedelta(hours=1))


def test_both_sides_of_a_pair_trade_rest_on_one_forecast(desk: sqlite3.Connection) -> None:
    both = forecast(desk, T0, market="ETH/USD", versus="BTC/USD")
    place(desk, forecast_id=both, market="ETH/USD")
    place(desk, forecast_id=both, market="BTC/USD", direction="short")
    assert [p.direction for p in load(desk, "explorative")] == ["long", "short"]


@pytest.mark.parametrize(
    ("mode", "allowed", "refused", "message"),
    [
        ("balanced", {"usd": 2500.0}, {"usd": 2501.0}, "25% of the account in one coin"),
        ("balanced", {"leverage": 3}, {"leverage": 4}, "leverage at most 3"),
        ("defensive", {"usd": 1000.0}, {"usd": 1001.0}, "10% of the account in one coin"),
        ("defensive", {}, {"leverage": 2}, "leverage at most 1"),
        ("explorative", {"usd": 1000.0, "leverage": 10}, {"usd": 10_001.0}, "in cash"),
    ],
)
def test_the_limits_of_the_modes(
    desk: sqlite3.Connection, mode: str, allowed: dict[str, Any], refused: dict[str, Any], message: str
) -> None:
    with pytest.raises(OrderRejected, match=message):
        place(desk, mode=MODES[mode], **refused)
    assert place(desk, mode=MODES[mode], **allowed).status == "open"


def test_the_defensive_mode_keeps_half_of_its_cash(desk: sqlite3.Connection) -> None:
    for i in range(5):
        place(desk, mode=MODES["defensive"], market=f"C{i}/USD", usd=990.0)
    with pytest.raises(OrderRejected, match="50% of the account must stay in cash"):
        place(desk, mode=MODES["defensive"], market="C9/USD", usd=990.0)


@pytest.mark.parametrize("standing", ["confirmed", "open", None])
def test_the_proven_mode_needs_a_confirmed_lesson(desk: sqlite3.Connection, standing: str | None) -> None:
    if standing == "confirmed":
        assert place(desk, mode=MODES["proven"], standing=lambda _: standing).status == "open"
    else:
        with pytest.raises(OrderRejected, match="confirmed"):
            place(desk, mode=MODES["proven"], standing=lambda _: standing)


def later(kraken: FakeKraken, hours: float) -> datetime:
    kraken.now = T0 + timedelta(hours=hours)
    return kraken.now


def ended(book: sqlite3.Connection) -> list[tuple[Any, ...]]:
    rows = book.execute("select status, exit_reason, closed_at from position where pnl is not null order by id")
    return [tuple(row) for row in rows]


def test_a_stop_between_two_runs_is_found_by_the_next_one(desk: sqlite3.Connection) -> None:
    place(desk, stop_pct=5.0)
    kraken = FakeKraken(T0)
    kraken.at = lambda _, end: 45000 if end == T0 + timedelta(minutes=10) else 50005
    advance_all(desk, 1, History(kraken), PRICES, later(kraken, 0.5))
    assert ended(desk) == [("closed", "stop", "2027-01-01T00:10:00Z")]
    assert desk.execute("select ended_in from position").fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError, match="fixed"):
        desk.execute("update position set pnl = 1")


def test_a_position_ends_with_its_forecast_at_the_price_of_that_time(desk: sqlite3.Connection) -> None:
    place(desk)
    place(desk, market="ETH/USD", entry="limit", entry_level=10000.0)
    kraken = FakeKraken(T0)
    kraken.at = lambda _, end: 60000 if end == T0 + timedelta(hours=4) else 50005
    advance_all(desk, 1, History(kraken), PRICES, later(kraken, 3))
    assert ended(desk) == []
    advance_all(desk, 1, History(kraken), PRICES, later(kraken, 6))
    assert ended(desk) == [
        ("closed", "time is over", "2027-01-01T04:00:00Z"),
        ("cancelled", "never reached its price", "2027-01-01T04:00:00Z"),
    ]
    assert desk.execute("select exit_price from position").fetchone()[0] == pytest.approx(60000 * (1 - SLIP - 0.0001))
    assert account(desk, "explorative", PRICES, kraken.now).cash > CAPITAL


@pytest.mark.parametrize(
    ("message", "hours", "count"), [("no answer", 6, 0), ("Unknown asset pair", 3, 0), ("Unknown asset pair", 6, 1)]
)
def test_a_failing_market_is_tried_again_but_a_delisted_one_ends_with_the_last_price(
    desk: sqlite3.Connection, message: str, hours: float, count: int
) -> None:
    place(desk)
    kraken = FakeKraken(T0)
    kraken.broken["BTC/USD"] = KrakenError(message)
    advance_all(desk, 1, History(kraken), PRICES, later(kraken, hours))
    assert len(ended(desk)) == count


def test_a_closed_market_ends_a_position_at_its_last_bid_without_another_half_spread(desk: sqlite3.Connection) -> None:
    place(desk)
    kraken = FakeKraken(T0)
    kraken.broken["BTC/USD"] = KrakenError("Unknown asset pair")
    advance_all(desk, 1, History(kraken), PRICES, later(kraken, 4))
    assert desk.execute("select exit_price from position").fetchone()[0] == pytest.approx(50000 * (1 - SLIP))


def test_the_agent_closes_positions_and_cancels_orders(desk: sqlite3.Connection) -> None:
    long, short = place(desk), place(desk, market="ETH/USD", direction="short")
    order = place(
        desk, market="ETH/USD", entry="limit", entry_level=40000.0, forecast_id=forecast(desk, T0, market="ETH/USD")
    )
    kraken = FakeKraken(T0)
    now = later(kraken, 0.25)
    closed = [close_position(desk, 1, History(kraken), "explorative", p.id, PRICE, now) for p in (long, short, order)]
    assert [p.exit_reason for p in closed] == ["closed by the agent"] * 2 + ["cancelled by the agent"]
    assert [p.exit_price for p in closed] == [
        pytest.approx(50000 * (1 - SLIP)),
        pytest.approx(50010 * (1 + SLIP)),
        None,
    ]
    assert closed[2].pnl == 0
    for position_id, mode in ((long.id, "explorative"), (99, "explorative")):
        with pytest.raises(OrderRejected, match="not one of your"):
            close_position(desk, 1, History(kraken), mode, position_id, PRICE, now)


def test_the_agent_cannot_choose_another_price_after_the_end(desk: sqlite3.Connection) -> None:
    position = place(desk)
    kraken = FakeKraken(T0)
    now = later(kraken, 4)
    assert now == position.closes_at
    with pytest.raises(OrderRejected, match="is over"):
        close_position(desk, 1, History(kraken), "explorative", position.id, PRICE, now)


def test_another_mode_cannot_close_it_and_a_stop_that_was_reached_before_counts(desk: sqlite3.Connection) -> None:
    position = place(desk, stop_pct=5.0)
    kraken = FakeKraken(T0)
    kraken.at = lambda _, end: 45000
    now = later(kraken, 0.25)
    with pytest.raises(OrderRejected, match="not one of your"):
        close_position(desk, 1, History(kraken), "proven", position.id, PRICE, now)
    assert close_position(desk, 1, History(kraken), "explorative", position.id, PRICE, now).exit_reason == "stop"


def test_an_account_that_lost_everything_gets_new_money_that_is_no_profit(desk: sqlite3.Connection) -> None:
    place(desk, usd=9900.0, quote=replace(PRICE, volume_usd=Decimal(10**9)), leverage=10)
    crashed = {"BTC/USD": (40000.0, 40000.0)}
    state = account(desk, "explorative", crashed, T0)
    assert state.total < 0
    assert refill(desk, state)
    again = account(desk, "explorative", crashed, T0)
    assert (again.refills, again.total, again.net) == (
        1,
        pytest.approx(state.total + CAPITAL),
        pytest.approx(state.net),
    )
    assert not refill(desk, account(desk, "proven", crashed, T0))
