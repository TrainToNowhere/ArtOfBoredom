"""Simulated positions, long and short, with leverage, waiting orders and stops.

Between two runs nobody watches the market, so every run plays the candles since the last one. A candle does not tell
in which order its prices came. Where that matters, the worse order is assumed:

- a stop is reached before the target of the same candle, and a target never in the candle of the opening;
- a limit order or a target is filled only if the price went beyond it, and never at a better price;
- a price that jumps over a stop closes at the price after the jump;
- a trailing stop follows the best price of earlier candles, and that of the same candle only for its close;
- without a trade nothing happens: such a candle only repeats the last price.

Every position stands for itself: with leverage, or short, it is liquidated as soon as only 40 % of the money that backs
it are left (Kraken does so for the whole account). A jump can cost more than the money in the position.

An account is not stored but calculated from its positions: what was not put into one is cash.
"""

import math
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timedelta
from typing import Any, Literal

from gambler.book import parse, stamp, transaction
from gambler.forecasts import MAX_REASONING, check_price
from gambler.history import History
from gambler.kraken import Candle, KrakenError, Pair, Ticker
from gambler.markets import SLIPPAGE, fees, margin_rate, order_limits
from gambler.modes import Mode

CAPITAL = 10_000.0
NEARLY_EMPTY = 0.05  # of the starting capital
MAIN_MARKETS = ("BTC/USD", "ETH/USD")
MARGIN_LEFT = 0.4  # Kraken liquidates at a margin level of 40 %
MARGIN_PERIOD = timedelta(hours=4)
Direction = Literal["long", "short"]
Entry = Literal["market", "limit", "stop"]
Status = Literal["waiting", "open", "closed", "cancelled"]
Prices = Mapping[str, tuple[float, float]]  # bid and ask


class OrderRejected(Exception):
    """Nothing was opened or closed."""


@dataclass(frozen=True)
class Position:
    id: int
    mode: str
    market: str
    direction: Direction
    leverage: int
    usd: float
    entry: Entry
    entry_level: float | None
    stop_pct: float | None
    target_pct: float | None
    trailing_pct: float | None
    maker: float
    taker: float
    half_spread: float
    closes_at: datetime
    checked_until: datetime
    status: Status
    opened_at: datetime | None = None
    entry_price: float | None = None
    volume: float = 0.0
    entry_costs: float = 0.0
    peak: float | None = None
    closed_at: datetime | None = None
    exit_price: float | None = None
    exit_reason: str | None = None
    pnl: float | None = None

    @property
    def sign(self) -> int:
        return 1 if self.direction == "long" else -1

    @property
    def margined(self) -> bool:
        """Needs borrowed money, or borrowed coins."""
        return self.leverage > 1 or self.direction == "short"

    @property
    def price(self) -> float:
        assert self.entry_price is not None  # noqa: S101 - the book guarantees it for opened positions
        return self.entry_price

    @property
    def size(self) -> float:
        """In USD at the opening, leverage included; of a waiting position what it will be."""
        return self.volume * self.price if self.entry_price else self.usd * self.leverage


@dataclass(frozen=True)
class Order:
    """What the agent asks for. Percentages count from the price of the opening; 0 means none."""

    direction: Direction
    usd: float
    leverage: int
    entry: Entry
    entry_level: float
    stop_pct: float
    target_pct: float
    trailing_pct: float
    reasoning: str


@dataclass(frozen=True)
class Account:
    mode: str
    cash: float
    total: float
    in_coins: Mapping[str, float]  # own money in the positions of a market, waiting ones included
    exposure: float  # size of the open positions in USD
    refills: int

    @property
    def net(self) -> float:
        """The result: the total without the money of the refills."""
        return self.total - self.refills * CAPITAL


# ---- one position -----------------------------------------------------------------------------


def opened(position: Position, price: float, at: datetime, *, maker: bool = False) -> Position:
    """The costs of the opening come out of ``usd``, the rest backs the position."""
    costs = (position.maker if maker else position.taker) + (margin_rate(position.market) if position.margined else 0)
    size = position.usd * position.leverage / (1 + costs * position.leverage)
    return replace(
        position, status="open", opened_at=at, entry_price=price, volume=size / price, entry_costs=size * costs,
        peak=price,
    )  # fmt: skip


def equity(position: Position, price: float, at: datetime) -> float:
    """What the position is worth at ``price``, before the costs of closing it."""
    if position.status == "waiting":
        return position.usd
    gain = position.sign * (price - position.price) * position.volume
    return position.usd - position.entry_costs - _margin_costs(position, at) + gain


def closed(position: Position, price: float, at: datetime, reason: str, *, maker: bool = False) -> Position:
    fee = position.volume * price * (position.maker if maker else position.taker)
    return replace(
        position, status="closed", closed_at=at, exit_price=price, exit_reason=reason,
        pnl=equity(position, price, at) - fee - position.usd,
    )  # fmt: skip


def paid(position: Position, at: datetime) -> float:
    """The fees and margin costs of an opened position until ``at``."""
    if position.closed_at is None or position.exit_price is None:
        return position.entry_costs + _margin_costs(position, at)
    fee = position.maker if position.exit_reason == "target" else position.taker
    closing = position.volume * position.exit_price * fee
    return position.entry_costs + _margin_costs(position, position.closed_at) + closing


def cancelled(position: Position, at: datetime, reason: str) -> Position:
    return replace(position, status="cancelled", closed_at=at, exit_reason=reason, pnl=0.0)


def play(position: Position, candles: Sequence[Candle], length: timedelta) -> Position:
    """What became of a waiting or open position during ``candles``."""
    for candle in candles:
        end = candle.start + length
        if not candle.volume:
            position = replace(position, checked_until=end)
            continue
        low, high, first, last = (float(p) for p in (candle.low, candle.high, candle.open, candle.close))
        just_opened = position.status == "waiting"
        if just_opened:
            position = _entered(position, low, high, first, candle.start)
        if position.status == "open":
            position = _left(position, low, high, first, last, end, just_opened)
        position = replace(position, checked_until=end)
        if position.status == "closed":
            break
    return position


def _entered(position: Position, low: float, high: float, first: float, at: datetime) -> Position:
    level, long = position.entry_level, position.sign > 0
    assert level is not None  # noqa: S101 - the book guarantees it for waiting positions
    if position.entry == "limit":
        beyond = low < level if long else high > level
        return opened(position, level, at, maker=True) if beyond else position
    reached = high >= level if long else low <= level
    price = max(level, first) if long else min(level, first)
    return opened(position, _worse(position, price, opening=True), at) if reached else position


def _left(
    position: Position, low: float, high: float, first: float, last: float, at: datetime, just_opened: bool
) -> Position:
    long, entry = position.sign > 0, position.price
    worst, best = (low, high) if long else (high, low)
    stops = [(level, reason) for level, reason in _stops(position, at) if (worst <= level if long else worst >= level)]
    if stops:
        level, reason = (max if long else min)(stops)  # the one that the price reaches first
        if not just_opened or position.entry == "limit":  # beyond a limit means nearer to the stop, or beyond it too
            level = min(level, first) if long else max(level, first)
        return closed(position, _worse(position, level, opening=False), at, reason)
    if position.target_pct is not None and not just_opened:
        target = entry * (1 + position.sign * position.target_pct / 100)
        if best > target if long else best < target:
            return closed(position, target, at, "target", maker=True)
    if just_opened:
        best = last  # the only price of this candle that surely came after the opening
    peak = max(position.peak or entry, best) if long else min(position.peak or entry, best)
    position = replace(position, peak=peak)
    trailing = [level for level, reason in _stops(position, at) if reason == "trailing stop"]
    if any(last <= level if long else last >= level for level in trailing):  # the close is after the best price
        return closed(position, _worse(position, trailing[0], opening=False), at, "trailing stop")
    return position


def _stops(position: Position, at: datetime) -> list[tuple[float, str]]:
    entry, sign = position.price, position.sign
    found = []
    if position.stop_pct is not None:
        found.append((entry * (1 - sign * position.stop_pct / 100), "stop"))
    if position.trailing_pct is not None:
        found.append(((position.peak or entry) * (1 - sign * position.trailing_pct / 100), "trailing stop"))
    if position.margined:
        backing = position.usd - position.entry_costs
        left = backing * (1 - MARGIN_LEFT) - _margin_costs(position, at)
        found.append((entry - sign * left / position.volume, "liquidation"))
    return found


def _margin_costs(position: Position, at: datetime) -> float:
    if not position.margined or position.opened_at is None:
        return 0.0
    borrowed = max(at - position.opened_at, timedelta(0))  # a report can look at a moment before the opening
    return borrowed // MARGIN_PERIOD * margin_rate(position.market) * position.size


def _worse(position: Position, price: float, *, opening: bool) -> float:
    """The price of a market order that is simulated later: half the spread and the slippage are lost."""
    buying = opening == (position.sign > 0)
    lost = position.half_spread + SLIPPAGE
    return price * (1 + lost) if buying else price * (1 - lost)


# ---- the book ---------------------------------------------------------------------------------


def open_account(conn: sqlite3.Connection, mode: str, prices: Prices, now: datetime) -> bool:
    """With the first run of a mode. The comparison buys half BTC and half ETH then. False if there is one."""
    if conn.execute("select 1 from account where mode = ?", (mode,)).fetchone():
        return False
    bought, spent = [], 0.0
    for market in MAIN_MARKETS:
        usd = CAPITAL / len(MAIN_MARKETS)
        bought.append(usd / (1 + fees(spent)[1]) / (prices[market][1] * (1 + SLIPPAGE)))
        spent += usd
    conn.execute(
        "insert into account(mode, started_at, hold_btc, hold_eth) values (?, ?, ?, ?)", (mode, stamp(now), *bought)
    )
    return True


def account(conn: sqlite3.Connection, mode: str, prices: Prices, now: datetime) -> Account:
    """A coin without any price counts with the price of the opening."""
    pnl = conn.execute("select coalesce(sum(pnl), 0) from position where mode = ?", (mode,)).fetchone()[0]
    refills = conn.execute("select refills from account where mode = ?", (mode,)).fetchone()[0]
    positions = load(conn, mode)
    in_coins: dict[str, float] = {}
    worth = exposure = 0.0
    for position in positions:
        in_coins[position.market] = in_coins.get(position.market, 0.0) + position.usd
        worth += equity(position, mark(position, prices), now)
        exposure += position.volume * mark(position, prices) if position.status == "open" else 0
    cash = CAPITAL * (1 + refills) + pnl - sum(in_coins.values())
    return Account(mode, cash, cash + worth, in_coins, exposure, refills)


def refill(conn: sqlite3.Connection, state: Account) -> bool:
    """Give an account that lost nearly everything the starting capital again, so that the learning goes on."""
    if state.total > NEARLY_EMPTY * CAPITAL:
        return False
    conn.execute("update account set refills = refills + 1 where mode = ?", (state.mode,))
    return True


def mark(position: Position, prices: Prices) -> float:
    """What closing the position would bring now: the bid for a long one, the ask for a short one."""
    fallback = position.entry_price or position.entry_level or 0.0
    bid, ask = prices.get(position.market, (fallback, fallback))
    return bid if position.sign > 0 else ask


def load(conn: sqlite3.Connection, mode: str | None = None) -> list[Position]:
    """The positions that are waiting or open; of all accounts without ``mode``."""
    rows = conn.execute(
        "select * from position where status in ('waiting', 'open') and (?1 is null or mode = ?1) order by id", (mode,)
    )
    return [_position(row) for row in rows]


def all_opened(conn: sqlite3.Connection, mode: str) -> list[Position]:
    """Every position that was really opened, also those that have ended."""
    rows = conn.execute("select * from position where mode = ? and entry_price is not null order by id", (mode,))
    return [_position(row) for row in rows]


def open_position(
    conn: sqlite3.Connection,
    run_id: int,
    mode: Mode,
    forecast_id: str,
    order: Order,
    *,
    pair: Pair,
    ticker: Ticker,
    prices: Prices,
    standing: Callable[[str], str | None],
    now: datetime,
) -> Position:
    """Open a position, or leave an order that waits for its price. It ends at the latest when the forecast is due."""
    forecast = conn.execute(
        "select * from forecast where id = ? and ? in (market, versus) and due_at > ?",
        (forecast_id, pair.name, stamp(now)),
    ).fetchone()
    if forecast is None:
        raise OrderRejected(f"a position needs a forecast for {pair.name} that is not due yet; make one first")
    _check_order(order, pair, ticker)
    check_price(ticker)
    state = account(conn, mode.name, prices, now)
    _check_mode(conn, mode, state, order, pair.name, forecast_id, standing)
    size = order.usd * order.leverage
    smallest, largest = order_limits(pair, ticker, opened_usd(conn, mode.name, pair.name, now))
    if largest < smallest:
        raise OrderRejected(
            f"{pair.name} is too thin for more positions now: at most 1 % of its daily volume within 24 hours"
        )
    if not smallest <= size <= largest:
        raise OrderRejected(f"usd x leverage for {pair.name} must be {smallest:.2f} to {largest:.2f}, not {size:.2f}")
    maker, taker = fees(traded_usd(conn, mode.name, now))
    bid, ask = float(ticker.bid), float(ticker.ask)
    position = Position(
        id=0,
        mode=mode.name,
        market=pair.name,
        direction=order.direction,
        leverage=order.leverage,
        usd=order.usd,
        entry=order.entry,
        entry_level=order.entry_level if order.entry != "market" else None,
        stop_pct=order.stop_pct or None,
        target_pct=order.target_pct or None,
        trailing_pct=order.trailing_pct or None,
        maker=maker,
        taker=taker,
        half_spread=(ask / bid - 1) / 2,
        closes_at=parse(forecast["due_at"]),
        checked_until=now,
        status="waiting",
    )
    if order.entry == "market":
        price = ask * (1 + SLIPPAGE) if position.sign > 0 else bid * (1 - SLIPPAGE)
        position = opened(position, price, now)
    values = _values(position) | {
        "run_id": run_id, "forecast_id": forecast_id, "reasoning": order.reasoning.strip(), "placed_at": stamp(now)
    }  # fmt: skip
    marks = ", ".join("?" * len(values))
    new_id = conn.execute(
        f"insert into position({', '.join(values)}) values ({marks})",  # noqa: S608 - names of fields
        tuple(values.values()),
    ).lastrowid
    return replace(position, id=new_id or 0)


def close_position(
    conn: sqlite3.Connection,
    run_id: int,
    history: History,
    mode: str,
    position_id: int,
    ticker: Ticker,
    now: datetime,
) -> Position:
    """Close an open position at the market price, or cancel a waiting order."""
    row = conn.execute("select * from position where id = ? and mode = ?", (position_id, mode)).fetchone()
    if row is None or row["status"] not in ("waiting", "open"):
        raise OrderRejected(f"position {position_id} is not one of your open positions or waiting orders")
    if now >= parse(row["closes_at"]):
        raise OrderRejected(f"position {position_id} is over: the next run ends it")
    position = _play_until(_position(row), history, now)  # a stop may have been reached before
    if position.status == "waiting":
        position = cancelled(position, now, "cancelled by the agent")
    elif position.status == "open":
        price = float(ticker.bid) * (1 - SLIPPAGE) if position.sign > 0 else float(ticker.ask) * (1 + SLIPPAGE)
        position = closed(position, price, now, "closed by the agent")
    _store(conn, run_id, position)
    return position


def advance_all(conn: sqlite3.Connection, run_id: int, history: History, prices: Prices, now: datetime) -> None:
    """Play what happened to all positions since the last run, and end those whose forecast is due.

    If ``kraken`` fails for a market, its positions are played with the next run.
    """
    for position in load(conn):
        due = now >= position.closes_at
        try:
            position = _play_until(position, history, now)
            price = history.price_at(position.market, position.closes_at, 4) if due else None
        except KrakenError as exc:
            if not (exc.unknown_market and due):
                continue
            price = None
        if due and position.status == "waiting":
            position = cancelled(position, position.closes_at, "never reached its price")
        elif due and position.status == "open":
            if price is not None:
                last = _worse(position, float(price), opening=False)
            else:
                last = mark(position, prices) * (1 - position.sign * SLIPPAGE)
            position = closed(position, last, position.closes_at, "time is over")
        _store(conn, run_id, position)


def traded_usd(conn: sqlite3.Connection, mode: str, now: datetime) -> float:
    """What the account bought and sold within 30 days; the fees depend on it."""
    since = stamp(now - timedelta(days=30))
    row = conn.execute(
        "select coalesce(sum(volume * entry_price * (opened_at > ?1)), 0) "
        "+ coalesce(sum(volume * exit_price * (closed_at > ?1)), 0) from position where mode = ?2",
        (since, mode),
    ).fetchone()
    return float(row[0])


def opened_usd(conn: sqlite3.Connection, mode: str, market: str, now: datetime) -> float:
    """The size of the positions of this market that were opened within the last 24 hours, and of the waiting ones."""
    row = conn.execute(
        "select coalesce(sum(usd * leverage), 0) from position "
        "where mode = ? and market = ? and (status = 'waiting' or opened_at > ?)",
        (mode, market, stamp(now - timedelta(days=1))),
    ).fetchone()
    return float(row[0])


def _play_until(position: Position, history: History, now: datetime) -> Position:
    until = min(now, position.closes_at)
    return play(position, *history.since(position.market, position.checked_until, until))


def _check_order(order: Order, pair: Pair, ticker: Ticker) -> None:
    if not order.reasoning.strip() or len(order.reasoning) > MAX_REASONING:
        raise OrderRejected(f"a position needs its reasoning, at most {MAX_REASONING} characters")
    numbers = (order.usd, order.entry_level, order.stop_pct, order.target_pct, order.trailing_pct)
    if not all(math.isfinite(number) and number >= 0 for number in numbers):
        raise OrderRejected("amounts, prices and percentages must be numbers from 0 on")
    if order.stop_pct >= 100 or order.trailing_pct >= 100 or (order.direction == "short" and order.target_pct >= 100):
        raise OrderRejected("a price cannot fall by 100 % or more")
    largest = pair.max_long if order.direction == "long" else pair.max_short
    if largest == 0:
        raise OrderRejected(f"{pair.name} cannot be sold short")
    if not 1 <= order.leverage <= largest:
        raise OrderRejected(f"leverage for {order.direction} {pair.name} must be 1 to {largest}")
    if order.entry == "market":
        return
    below = order.entry_level < float(ticker.bid) and order.entry_level > 0
    above = order.entry_level > float(ticker.ask)
    if not (below if (order.entry == "limit") == (order.direction == "long") else above):
        raise OrderRejected(
            "a limit order waits for a better price than now (long: lower, short: higher), "
            f"a stop order for a worse one; now {float(ticker.bid):g} to {float(ticker.ask):g}"
        )


def _check_mode(
    conn: sqlite3.Connection,
    mode: Mode,
    state: Account,
    order: Order,
    market: str,
    forecast_id: str,
    standing: Callable[[str], str | None],
) -> None:
    if order.usd > state.cash:
        raise OrderRejected(f"you have {state.cash:.2f} USD in cash")
    if state.cash - order.usd < mode.min_cash * state.total:
        raise OrderRejected(f"mode {mode.name}: {mode.min_cash:.0%} of the account must stay in cash")
    in_coin = state.in_coins.get(market, 0.0) + order.usd
    if mode.max_share is not None and in_coin > mode.max_share * state.total:
        raise OrderRejected(f"mode {mode.name}: at most {mode.max_share:.0%} of the account in one coin")
    if mode.max_leverage is not None and order.leverage > mode.max_leverage:
        raise OrderRejected(f"mode {mode.name}: leverage at most {mode.max_leverage}")
    if mode.proven_only:
        lessons = conn.execute("select lesson_id from forecast_lesson where forecast_id = ?", (forecast_id,)).fetchall()
        if not any(standing(lesson_id) == "confirmed" for (lesson_id,) in lessons):
            raise OrderRejected(f"mode {mode.name}: the forecast must name a lesson that the memory has confirmed")


_TIMES = frozenset({"closes_at", "checked_until", "opened_at", "closed_at"})


def _position(row: sqlite3.Row) -> Position:
    values: dict[str, Any] = {field.name: row[field.name] for field in fields(Position)}
    values |= {name: parse(values[name]) for name in _TIMES if values[name] is not None}
    return Position(**values)


def _values(position: Position) -> dict[str, object]:
    values = asdict(position)
    del values["id"]
    return {k: stamp(v) if isinstance(v, datetime) else v for k, v in values.items()}


def _store(conn: sqlite3.Connection, run_id: int, position: Position) -> None:
    values = _values(position) | {"ended_in": run_id if position.pnl is not None else None}
    with transaction(conn):
        conn.execute(
            f"update position set {', '.join(f'{name} = ?' for name in values)} where id = ?",  # noqa: S608 - names of fields
            (*values.values(), position.id),
        )
