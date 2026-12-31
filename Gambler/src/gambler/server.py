"""MCP tools of the agent: observe, forecast, trade with simulated money.

The run a call belongs to comes from the environment, never from an argument, and the tools stop working when that run
is over. Every argument is required, so that a misspelt one is an error instead of being ignored.
"""

import json
import os
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

import anyio.to_thread
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field
from silly_questions.daemon.client import DaemonClient

from gambler import briefing as text
from gambler.book import open_book
from gambler.forecasts import (
    ForecastRejected,
    Reported,
    base_rate,
    check_forecast,
    check_new,
    check_price,
    history_interval,
    make_forecast,
)
from gambler.kraken import Interval, Kraken, KrakenError, Pair, Side, Ticker
from gambler.markets import allowed, load_excluded, order_limits
from gambler.memory import TIMEOUT_S, reported_in
from gambler.settings import Settings, load_settings
from gambler.trading import AGENT, OrderRejected, place_order, traded_usd

SERVER_NAME = "gambler"
RUN_ENV = "GAMBLER_RUN"
ALL = "all"
_INTERVALS: dict[str, Interval] = {"1m": 1, "1h": 60, "1d": 1440}
_SORTS = {"volume": "volume_usd desc", "gain": "change_pct desc", "loss": "change_pct asc"}

Market = Annotated[str, Field(description="A market against USD, e.g. BTC/USD.")]
MovePct = Annotated[
    float,
    Field(description="Change of the price in percent: 2.5 means at least 2.5 % above now, -1 at least 1 % below."),
]
Hours = Annotated[int, Field(ge=1, le=720, description="In how many hours the price is compared: 1 to 720 (30 days).")]


class Desk:
    """The tools without the protocol. One call at a time: calls share the binary, the book and the balance."""

    def __init__(
        self, settings: Settings, run_id: int, kraken: Kraken, reported: Reported, clock: Callable[[], datetime]
    ) -> None:
        self._settings = settings
        self._run_id = run_id
        self._kraken = kraken
        self._reported = reported
        self._clock = clock
        self._pairs: dict[str, Pair] | None = None
        self._lock = threading.Lock()

    def call(self, action: Callable[[sqlite3.Connection], str]) -> str:
        with self._lock, closing(open_book(self._settings.book)) as conn:
            run = conn.execute("select status from run where id = ?", (self._run_id,)).fetchone()
            if run is None or run["status"] != "running":
                raise ToolError("this run is over")
            try:
                return action(conn)
            except (KrakenError, OrderRejected, ForecastRejected) as exc:
                raise ToolError(str(exc)) from exc

    def briefing(self, conn: sqlite3.Connection) -> str:
        return text.briefing(conn, self._run_id, self._clock(), self._kraken.balance(AGENT), self._reported)

    def markets(self, conn: sqlite3.Connection, sort: str, limit: int) -> str:
        rows = conn.execute(
            f"select * from price where run_id = ? order by {_SORTS[sort]} limit ?",  # noqa: S608 - fixed words
            (self._run_id, limit),
        )
        return "\n".join(text.market_line(row) for row in rows)

    def candles(self, conn: sqlite3.Connection, market: str, interval: str, limit: int) -> str:
        self._pair(market)
        lines = [
            f"{candle.start:%Y-%m-%dT%H:%MZ},"
            + ",".join(text.number(n) for n in (candle.open, candle.high, candle.low, candle.close, candle.volume))
            for candle in self._kraken.candles(market, _INTERVALS[interval])[-limit:]
        ]
        return "\n".join(["start,open,high,low,close,volume (the last candle is not finished)", *lines])

    def activity(self, conn: sqlite3.Connection, market: str) -> str:
        self._pair(market)
        activity = self._kraken.activity(market)
        if not (activity.trades and activity.asks and activity.bids):
            return f"{market}: nobody is trading"
        usd = {
            side: sum(float(t.price * t.volume) for t in activity.trades if t.side == side) for side in ("buy", "sell")
        }
        first, last = activity.trades[0].at, activity.trades[-1].at
        largest = sorted(activity.trades, key=lambda t: t.price * t.volume, reverse=True)[:5]
        ask, bid = activity.asks[0][0], activity.bids[0][0]
        lines = [
            f"{market}: latest {len(activity.trades)} trades from {first:%Y-%m-%dT%H:%MZ} to {last:%Y-%m-%dT%H:%MZ}",
            f"bought by takers: {usd['buy']:,.0f} USD, sold by takers: {usd['sell']:,.0f} USD",
            "largest trades: "
            + "; ".join(f"{t.side} {float(t.price * t.volume):,.0f} USD at {text.number(t.price)}" for t in largest),
            f"order book: best ask {text.number(ask)}, best bid {text.number(bid)}, "
            f"spread {(ask / bid - 1) * 100:.3f} %",
            f"offered in the {len(activity.asks)} best asks: {sum(float(p * v) for p, v in activity.asks):,.0f} USD, "
            f"wanted in the {len(activity.bids)} best bids: {sum(float(p * v) for p, v in activity.bids):,.0f} USD",
        ]
        return "\n".join(lines)

    def base_rate(self, conn: sqlite3.Connection, market: str, move_pct: float, hours: int) -> str:
        rate = self._base_rate(market, _decimal(move_pct), hours)
        return f"{market} moved at least {move_pct:+g} % within {hours} h in {rate:.0%} of the past windows"

    def forecast(
        self,
        conn: sqlite3.Connection,
        market: str,
        move_pct: float,
        hours: int,
        probability: float,
        reasoning: str,
        lessons: list[str],
    ) -> str:
        move = _decimal(move_pct)
        check_forecast(move, hours, probability, reasoning, lessons)
        ticker = self._ticker(market)
        check_price(ticker)
        price, now = ticker.last, self._clock()
        check_new(conn, self._run_id, market, move, hours, price, now)
        rate = self._base_rate(market, move, hours)
        forecast_id = make_forecast(
            conn,
            self._run_id,
            market,
            move,
            hours,
            probability,
            reasoning,
            lessons,
            price=price,
            base_rate=rate,
            now=now,
        )
        due = conn.execute("select due_at from forecast where id = ?", (forecast_id,)).fetchone()[0]
        return json.dumps(
            {"forecast_id": forecast_id, "price": text.number(price), "base_rate": round(rate, 3), "due_at": due}
        )

    def order(
        self, conn: sqlite3.Connection, market: str, side: Side, usd: float, forecast_id: str, reasoning: str
    ) -> str:
        pair, ticker = self._pair(market), self._ticker(market)
        fill = place_order(
            conn,
            self._kraken,
            self._run_id,
            pair=pair,
            side=side,
            usd=_decimal(usd),
            forecast_id=forecast_id,
            reasoning=reasoning,
            ticker=ticker,
            now=self._clock(),
        )
        cash = self._kraken.balance(AGENT)["USD"]
        return (
            f"{fill.side} {text.number(fill.volume)} {pair.base} at {text.number(fill.price)}, "
            f"fee {fill.fee:.2f} USD; cash now {cash:.2f} USD"
        )

    def limits(self, conn: sqlite3.Connection, market: str) -> str:
        traded = traded_usd(conn, market, self._clock())
        smallest, largest = order_limits(self._pair(market), self._ticker(market), traded)
        return (
            f"{market}: smallest order {smallest:.2f} USD, largest {largest:.2f} USD (1 % of the daily volume, "
            f"minus {traded:.2f} USD that you traded within 24 hours)"
        )

    def open_forecasts(self, conn: sqlite3.Connection, market: str, limit: int) -> str:
        return text.open_forecasts(conn, None if market == ALL else market, limit)

    def history(self, conn: sqlite3.Connection, limit: int) -> str:
        return f"SETTLED FORECASTS\n{text.forecasts(conn, limit)}\n\nTRADES\n{text.trades(conn, limit)}"

    def _pair(self, market: str) -> Pair:
        if self._pairs is None:
            self._pairs = allowed(self._kraken.pairs(), load_excluded(self._settings.markets_file))
        if market not in self._pairs:
            raise ToolError(f"{market!r} is not tradable here; use the markets tool to find coins")
        return self._pairs[market]

    def _ticker(self, market: str) -> Ticker:
        self._pair(market)
        return self._kraken.tickers([market])[market]

    def _base_rate(self, market: str, move_pct: Decimal, hours: int) -> float:
        self._pair(market)
        return base_rate(self._kraken.candles(market, history_interval(hours)), move_pct, hours)


def build_server(desk: Desk) -> MCPServer:
    server = MCPServer(SERVER_NAME)

    async def run(action: Callable[[sqlite3.Connection], str]) -> str:
        return await anyio.to_thread.run_sync(lambda: desk.call(action))

    @server.tool()
    async def briefing() -> str:
        """The state of this run: portfolio, market, evidence to report, settled and open forecasts. Call it first."""
        return await run(desk.briefing)

    @server.tool()
    async def markets(
        sort: Annotated[Literal["volume", "gain", "loss"], Field(description="Order of the list.")],
        limit: Annotated[int, Field(ge=1, le=100, description="How many markets.")],
    ) -> str:
        """All coins you can trade, with the prices of the start of this run."""
        return await run(lambda conn: desk.markets(conn, sort, limit))

    @server.tool()
    async def candles(
        market: Market,
        interval: Annotated[Literal["1m", "1h", "1d"], Field(description="Length of a candle.")],
        limit: Annotated[int, Field(ge=1, le=200, description="How many of the latest candles.")],
    ) -> str:
        """Past prices of a market as CSV."""
        return await run(lambda conn: desk.candles(conn, market, interval, limit))

    @server.tool()
    async def activity(market: Market) -> str:
        """What other traders do right now: latest trades, who buys and sells, order book."""
        return await run(lambda conn: desk.activity(conn, market))

    @server.tool()
    async def limits(market: Market) -> str:
        """The smallest and largest order for a market. Thin markets allow none."""
        return await run(lambda conn: desk.limits(conn, market))

    @server.tool()
    async def base_rate(market: Market, move_pct: MovePct, hours: Hours) -> str:
        """How often the price moved at least that far in the past. A forecast is only good if it beats this."""
        return await run(lambda conn: desk.base_rate(conn, market, move_pct, hours))

    @server.tool()
    async def forecast(
        market: Market,
        move_pct: MovePct,
        hours: Hours,
        probability: Annotated[float, Field(description="How likely you think it is, 0.01 to 0.99.")],
        reasoning: Annotated[str, Field(description="Why you expect this, at most 500 characters.")],
        lessons: Annotated[
            list[str],
            Field(
                description="Ids of the lessons this forecast tests: their condition is met now, and the forecast "
                "states exactly what they expect. [] if none. They cannot be added later."
            ),
        ],
    ) -> str:
        """Make a forecast. It cannot be changed; it is settled with the price at its due time. At most 5 in one run.
        One that says nearly the same as an open one is refused; look at open_forecasts first."""
        return await run(lambda conn: desk.forecast(conn, market, move_pct, hours, probability, reasoning, lessons))

    @server.tool()
    async def order(
        market: Market,
        side: Annotated[Side, Field(description="buy or sell")],
        usd: Annotated[
            float, Field(description="buy: what you spend including costs; sell: the value of the coins to sell.")
        ],
        forecast_id: Annotated[str, Field(description="The open forecast for this market that it rests on.")],
        reasoning: Annotated[str, Field(description="Why this order and this size, at most 500 characters.")],
    ) -> str:
        """Buy or sell at the market price with simulated money. Needs an open forecast for this market."""
        return await run(lambda conn: desk.order(conn, market, side, usd, forecast_id, reasoning))

    @server.tool()
    async def open_forecasts(
        market: Annotated[str, Field(description="A market such as BTC/USD, or 'all'.")],
        limit: Annotated[int, Field(ge=1, le=50, description="How many, the next due first.")],
    ) -> str:
        """Your forecasts that are not settled yet, also of earlier runs."""
        return await run(lambda conn: desk.open_forecasts(conn, market, limit))

    @server.tool()
    async def history(limit: Annotated[int, Field(ge=1, le=100, description="How many of each.")]) -> str:
        """Your latest settled forecasts and trades, newest first."""
        return await run(lambda conn: desk.history(conn, limit))

    return server


def utc_now() -> datetime:
    return datetime.now(UTC)


def _decimal(value: float) -> Decimal:
    return Decimal(str(value))


def main() -> None:
    settings = load_settings()
    reported = reported_in(DaemonClient(settings.memory_socket, TIMEOUT_S))
    desk = Desk(settings, int(os.environ[RUN_ENV]), settings.kraken(), reported, utc_now)
    build_server(desk).run("stdio")  # stdout carries the protocol: nothing else may print to it


if __name__ == "__main__":
    main()
