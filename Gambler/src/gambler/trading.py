"""Simulated orders of the agent, and the two portfolios: the agent's, and buy and hold as the comparison."""

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Protocol

from gambler.book import stamp
from gambler.forecasts import MAX_REASONING
from gambler.kraken import Fill, KrakenError, Pair, Side, Ticker
from gambler.markets import FEE, SLIPPAGE, order_limits

AGENT, HOLD = "agent", "hold"  # paper workspaces
CAPITAL = Decimal(10_000)
HOLD_MARKETS = ("BTC/USD", "ETH/USD")
MAIN_COINS = frozenset({"BTC", "ETH"})
_WHOLE_POSITION = Decimal("0.01")  # a sale within 1 % of the position's value means all of it


class Exchange(Protocol):
    def create_workspace(self, name: str, capital: Decimal, fee: Decimal, slippage: Decimal) -> None: ...
    def tickers(self, names: Sequence[str]) -> dict[str, Ticker]: ...
    def balance(self, workspace: str) -> dict[str, Decimal]: ...
    def fills(self, workspace: str) -> list[Fill]: ...
    def paper(self, workspace: str, side: Side, name: str, volume: Decimal) -> Fill: ...


class OrderRejected(Exception):
    """The order was not carried out, or it is not known yet whether it was."""


@dataclass(frozen=True)
class Value:
    total: float
    largest_share: float  # of the largest position in the total
    other_share: float  # of the coins other than BTC and ETH


def place_order(
    conn: sqlite3.Connection,
    exchange: Exchange,
    run_id: int,
    *,
    pair: Pair,
    side: Side,
    usd: Decimal,
    forecast_id: str,
    reasoning: str,
    ticker: Ticker,
    now: datetime,
) -> Fill:
    """Buy for ``usd`` including costs, or sell coins worth ``usd``. Needs an open forecast for this market.

    The order is stored before it is sent, so that one without an answer is neither lost nor placed twice.
    """
    if not reasoning.strip():
        raise OrderRejected("an order needs its reasoning")
    if len(reasoning) > MAX_REASONING:
        raise OrderRejected(f"the reasoning must not be longer than {MAX_REASONING} characters")
    if not conn.execute(
        "select 1 from forecast where id = ? and market = ? and due_at > ?", (forecast_id, pair.name, stamp(now))
    ).fetchone():
        raise OrderRejected(f"an order needs a forecast for {pair.name} that is not due yet; make one first")
    if conn.execute("select 1 from trade where status = 'pending'").fetchone():
        raise OrderRejected("the result of an earlier order is not known yet; it is looked up before the next run")
    _check_limits(pair, usd, *order_limits(pair, ticker, traded_usd(conn, pair.name, now)))
    volume = _volume(exchange.balance(AGENT), pair, side, usd, ticker)
    trade_id = conn.execute(
        "insert into trade(run_id, forecast_id, market, side, usd, volume, reasoning, placed_at) "
        "values (?, ?, ?, ?, ?, ?, ?, ?)",
        (run_id, forecast_id, pair.name, side, f"{usd:f}", f"{volume:f}", reasoning.strip(), stamp(now)),
    ).lastrowid
    try:
        fill = exchange.paper(AGENT, side, pair.name, volume)
    except KrakenError as exc:
        if exc.sent:
            raise OrderRejected(f"{exc}; whether the order was placed is not known yet, do not repeat it") from exc
        conn.execute("update trade set status = 'failed', error = ? where id = ?", (str(exc), trade_id))
        raise OrderRejected(str(exc)) from exc
    _store_fill(conn, trade_id, fill)
    return fill


def traded_usd(conn: sqlite3.Connection, market: str, now: datetime) -> Decimal:
    """What the agent bought and sold in this market within the last 24 hours."""
    rows = conn.execute(
        "select usd from trade where market = ? and status <> 'failed' and placed_at > ?",
        (market, stamp(now - timedelta(days=1))),
    )
    return sum((Decimal(usd) for (usd,) in rows), Decimal(0))


def recover_pending(conn: sqlite3.Connection, exchange: Exchange) -> None:
    """Look up orders that never got an answer in the history of ``kraken``."""
    for trade in conn.execute("select * from trade where status = 'pending' order by id").fetchall():
        known = {row[0] for row in conn.execute("select fill_id from trade where fill_id is not null")}
        wanted = (trade["market"].replace("/", ""), trade["side"], Decimal(trade["volume"]))
        found = [f for f in exchange.fills(AGENT) if f.id not in known and (f.pair, f.side, f.volume) == wanted]
        if found:
            _store_fill(conn, trade["id"], found[0])
        else:
            conn.execute("update trade set status = 'failed', error = 'never placed' where id = ?", (trade["id"],))


def set_up_portfolios(exchange: Exchange) -> bool:
    """Create both workspaces and buy the comparison: half BTC, half ETH. True if anything was missing."""
    changed = False
    for name in (AGENT, HOLD):
        try:
            exchange.create_workspace(name, CAPITAL, FEE, SLIPPAGE)
            changed = True
        except KrakenError as exc:
            if "already exists" not in str(exc):
                raise
    tickers = exchange.tickers(HOLD_MARKETS)
    for market in HOLD_MARKETS:
        held = exchange.balance(HOLD)
        if held.get(market.split("/")[0], Decimal(0)) == 0:
            usd = min(CAPITAL / len(HOLD_MARKETS), held["USD"])
            exchange.paper(HOLD, "buy", market, _bought(usd, tickers[market], 8))
            changed = True
    return changed


def portfolio_value(balance: Mapping[str, Decimal], bids: Mapping[str, float]) -> Value:
    """What the portfolio would bring at the bid prices; a coin without a price counts nothing."""
    coins = {c: float(n) * bids.get(f"{c}/USD", 0.0) for c, n in balance.items() if c != "USD"}
    total = float(balance["USD"]) + sum(coins.values())
    if total <= 0:
        return Value(0, 0, 0)
    other = sum(value for coin, value in coins.items() if coin not in MAIN_COINS)
    return Value(total, max(coins.values(), default=0.0) / total, other / total)


def _check_limits(pair: Pair, usd: Decimal, smallest: Decimal, largest: Decimal) -> None:
    if largest < smallest:
        raise OrderRejected(
            f"{pair.name} is too thin for more orders now: at most 1 % of its daily volume within 24 hours"
        )
    if not usd.is_finite() or not smallest <= usd <= largest:
        raise OrderRejected(f"usd for {pair.name} must be at least {smallest:.2f} and at most {largest:.2f}")


def _volume(balance: Mapping[str, Decimal], pair: Pair, side: Side, usd: Decimal, ticker: Ticker) -> Decimal:
    if side == "buy":
        if usd > balance["USD"]:
            raise OrderRejected(f"you hold {balance['USD']:.2f} USD")
        return _bought(usd, ticker, pair.lot_decimals)
    held = balance.get(pair.base, Decimal(0))
    value = held * ticker.bid
    if usd > value * (1 + _WHOLE_POSITION):
        raise OrderRejected(f"you hold {value:.2f} USD worth of {pair.base}")
    return held if usd >= value * (1 - _WHOLE_POSITION) else _rounded(usd / ticker.bid, pair.lot_decimals)


def _bought(usd: Decimal, ticker: Ticker, decimals: int) -> Decimal:
    return _rounded(usd / (ticker.ask * (1 + SLIPPAGE) * (1 + FEE)), decimals)


def _rounded(volume: Decimal, decimals: int) -> Decimal:
    return volume.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_DOWN)


def _store_fill(conn: sqlite3.Connection, trade_id: int | None, fill: Fill) -> None:
    conn.execute(
        "update trade set status = 'filled', fill_id = ?, price = ?, fee = ? where id = ?",
        (fill.id, f"{fill.price:f}", f"{fill.fee:f}", trade_id),
    )
