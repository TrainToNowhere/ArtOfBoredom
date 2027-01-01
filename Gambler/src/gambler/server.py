"""MCP tools of the agent: observe, experiment, forecast, trade with simulated money.

The run a call belongs to, and with it the mode, comes from the environment, never from an argument, and the tools stop
working when that run is over. Every argument is required, so that a misspelt one is an error instead of being ignored.
"""

import json
import os
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

import anyio.to_thread
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field
from silly_questions.daemon.client import DaemonClient, DaemonUnavailable

from gambler import briefing as text
from gambler import patterns, positions
from gambler.book import latest_prices, open_book, parse
from gambler.coverage import swings
from gambler.experiments import (
    ExperimentRejected,
    Idea,
    Verdict,
    conclude,
    note_research,
    require_open,
    start_experiment,
)
from gambler.forecasts import (
    ForecastRejected,
    Reported,
    base_rate,
    check_forecast,
    check_new,
    check_price,
    history_interval,
    make_forecast,
    relation,
)
from gambler.history import History
from gambler.known import Embed, known
from gambler.kraken import Candle, Interval, Kraken, KrakenError, Pair, Ticker
from gambler.markets import allowed, fees, load_excluded, margin_rate, order_limits
from gambler.memory import TIMEOUT_S, Standing, embed_in, reported_in, standing_in, strict
from gambler.modes import DEFAULT, MODES, Mode
from gambler.patterns import MAX_LOOKBACK, MOST_TRADED, Pattern, PatternRejected, Signal, Term
from gambler.positions import Direction, Entry, Order, OrderRejected
from gambler.settings import Settings, load_settings

SERVER_NAME = "gambler"
RUN_ENV = "GAMBLER_RUN"
DEADLINE_ENV = "GAMBLER_DEADLINE"
HURRY = timedelta(minutes=6)  # what a report to the memory needs, with some room
ALL = "all"
NONE = "none"
_INTERVALS: dict[str, Interval] = {"1m": 1, "15m": 15, "1h": 60, "1d": 1440}
_SORTS = {"volume": "volume_usd desc", "gain": "change_pct desc", "loss": "change_pct asc"}
_REFUSALS = (KrakenError, OrderRejected, ForecastRejected, ExperimentRejected, PatternRejected)

Market = Annotated[str, Field(description="A market against USD, e.g. BTC/USD.")]
Versus = Annotated[
    str,
    Field(
        description="'none', or a second market: then the price is the first one divided by this one. ETH/USD versus "
        "BTC/USD rises if ETH does better than BTC, whatever the whole market does (pair trade)."
    ),
]
MovePct = Annotated[
    float,
    Field(description="Change of the price in percent: 2.5 means at least 2.5 % above now, -1 at least 1 % below."),
]
Hours = Annotated[int, Field(ge=1, le=720, description="In how many hours the price is compared: 1 to 720 (30 days).")]
Probability = Annotated[float, Field(description="How likely you think it is, 0.01 to 0.99.")]
WhyForecast = Annotated[str, Field(description="Why you expect this, at most 500 characters.")]
Lessons = Annotated[
    list[str],
    Field(
        description="Ids of the lessons this forecast tests: their condition is met now, and the forecast "
        "states exactly what they expect. [] if none. They cannot be added later."
    ),
]
PositionMarket = Annotated[str, Field(description="The market of the forecast, or the one it is compared with.")]
Side = Annotated[Direction, Field(description="long earns when the price rises, short when it falls.")]
Usd = Annotated[float, Field(description="Your own money in it, costs of the opening included.")]
Leverage = Annotated[int, Field(description="1: only your own money. The size is usd x leverage.")]
EntryKind = Annotated[
    Entry,
    Field(
        description="market: now. limit: waits for a better price (long: lower, short: higher) and costs less. "
        "stop: waits until the price breaks out (long: higher, short: lower)."
    ),
]
EntryPrice = Annotated[float, Field(description="The price that limit or stop waits for; 0 for market.")]
StopPct = Annotated[float, Field(description="Stop-loss: so many percent against you ends it. 0: none.")]
TargetPct = Annotated[float, Field(description="Take-profit: so many percent for you ends it. 0: none.")]
TrailingPct = Annotated[
    float, Field(description="Trailing stop: so many percent back from the best price ends it. 0: none.")
]
WhyOrder = Annotated[str, Field(description="Why this order, size and exit, at most 500 characters.")]


class Condition(BaseModel):
    """One condition on the past prices, true or false at the end of a candle."""

    model_config = {"extra": "forbid"}

    signal: Annotated[
        Signal,
        Field(
            description="change: in percent over so many candles. versus_btc: the same minus the change of BTC. "
            "btc_change: that of BTC. from_high, from_low, from_average: distance in percent from the highest, lowest, "
            "average price of so many candles (from_high is 0 or negative). range: highest above lowest price in "
            "percent. volume: compared with up to ten times as many candles before, 2 means twice as much. rsi: 0 to "
            "100. streak: candles in a row that rose, negative: fell. hour: 0 to 23 UTC at the end of the candle. "
            "weekday: that of the same moment, 0 is Monday. A daily candle ends at midnight, when the next day begins: "
            "4 (Friday) is true after the candle of Thursday, and the expectation begins with Friday."
        ),
    ]
    candles: Annotated[
        int, Field(ge=1, le=MAX_LOOKBACK, description="How many; 1 for streak, hour and weekday, which ignore it.")
    ]
    op: Literal["at_least", "at_most"]
    value: float


class NewPosition(BaseModel):
    """A position that is opened together with its forecast."""

    model_config = {"extra": "forbid"}

    market: PositionMarket
    direction: Side
    usd: Usd
    leverage: Leverage
    entry: EntryKind
    entry_price: EntryPrice
    stop_pct: StopPct
    target_pct: TargetPct
    trailing_pct: TrailingPct
    reasoning: WhyOrder

    @property
    def order(self) -> Order:
        return Order(
            self.direction,
            self.usd,
            self.leverage,
            self.entry,
            self.entry_price,
            self.stop_pct,
            self.target_pct,
            self.trailing_pct,
            self.reasoning,
        )


class NewForecast(BaseModel):
    """A forecast that is made together with its experiment."""

    model_config = {"extra": "forbid"}

    market: Market
    versus: Versus
    move_pct: MovePct
    hours: Hours
    probability: Probability
    reasoning: WhyForecast
    lessons: Lessons
    positions: Annotated[
        list[NewPosition], Field(description="Positions that rest on this forecast, as in `open_position`. [] if none.")
    ]


class Desk:
    """The tools without the protocol. One call at a time: calls share the binary, the book and the balance."""

    def __init__(
        self,
        settings: Settings,
        run_id: int,
        kraken: Kraken,
        reported: Reported,
        standing: Standing,
        embed: Embed,
        clock: Callable[[], datetime],
        deadline: datetime,
    ) -> None:
        self._settings = settings
        self._run_id = run_id
        self._kraken = kraken
        self._history = History(kraken)  # for patterns: the same candles for every check of this run
        self._reported = reported
        self._standing = standing
        self._embed = embed
        self._looked_up = False  # whether the agent asked in this run what is known already
        self._clock = clock
        self._deadline = deadline
        self._mode: Mode = MODES[DEFAULT]
        self._pairs: dict[str, Pair] | None = None
        self._lock = threading.Lock()

    def call(self, action: Callable[[sqlite3.Connection], str]) -> str:
        with self._lock, closing(open_book(self._settings.book)) as conn:
            run = conn.execute("select status, mode from run where id = ?", (self._run_id,)).fetchone()
            if run is None or run["status"] != "running":
                raise ToolError("this run is over")
            self._mode = MODES[run["mode"]]
            try:
                return action(conn) + self._hurry()
            except (*_REFUSALS, DaemonUnavailable) as exc:
                raise ToolError(_why(exc)) from exc

    def _hurry(self) -> str:
        left = self._deadline - self._clock()
        if left > HURRY:
            return ""
        return f"\n\n{left // timedelta(minutes=1)} minutes left: report to the memory now, then end"

    def briefing(self, conn: sqlite3.Connection) -> str:
        return text.briefing(
            conn, self._run_id, self._mode, self._clock(), self._reported, strict(conn, self._standing)
        )

    def known(self, conn: sqlite3.Connection, questions: list[str]) -> str:
        self._looked_up = True  # also if it fails: a silent memory must not stop the experiments
        return known(conn, self._settings.vectors, self._embed, strict(conn, self._standing), questions)

    def markets(self, conn: sqlite3.Connection, sort: str, limit: int) -> str:
        rows = conn.execute(
            f"select * from price where run_id = ? order by {_SORTS[sort]} limit ?",  # noqa: S608 - fixed words
            (self._run_id, limit),
        )
        kinds = swings(conn)
        return "\n".join(text.market_line(row, kinds) for row in rows)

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

    def derivatives(self, conn: sqlite3.Connection, limit: int) -> str:
        found = sorted(self._kraken.derivatives(), key=lambda d: d.open_interest_usd, reverse=True)
        return "\n".join(
            f"{d.base}: funding {d.funding_pct_day:+.3f} % a day, future {d.premium_pct:+.3f} % above the coin, "
            f"open interest {d.open_interest_usd:,.0f} USD"
            for d in found[:limit]
        )

    def base_rate(self, conn: sqlite3.Connection, market: str, versus: str, move_pct: float, hours: int) -> str:
        rate = self._base_rate(market, _optional(versus), _decimal(move_pct), hours)
        name = market if versus == NONE else f"{market} versus {versus}"
        return f"{name} was at least {move_pct:+g} % away after {hours} h in {rate:.1%} of the past windows"

    def what_if(
        self, conn: sqlite3.Connection, scope: str, interval: str, when: list[Condition], move_pct: float, hours: int
    ) -> str:
        if scope != MOST_TRADED:
            self._pair(scope)
        terms = tuple(Term(c.signal, c.candles, c.op, c.value) for c in when)
        pattern = Pattern(scope, _INTERVALS[interval], terms, move_pct, hours)
        patterns.check(pattern)
        by_volume = [
            row[0]
            for row in conn.execute(
                "select market from price where run_id = ? order by volume_usd desc limit ?",
                (self._run_id, patterns.TOP),
            )
        ]
        series = patterns.load_series(self._history, pattern, by_volume)
        finding = patterns.examine(pattern, series)
        if finding is None:
            return f"{pattern.text}: never happened in the past prices"
        pattern_id = patterns.store(conn, self._run_id, pattern, finding, self._clock())
        verdict = (
            "PROMISING: worth an experiment with new forecasts, and a rule to watch"
            if finding.promising
            else f"not convincing (it needs {patterns.MIN_WINDOWS} windows, clearly more than the base rate, and an "
            "advantage in both halves)"
        )
        return (
            f"{pattern_id} {pattern.text}\n"
            f"since {finding.since:%Y-%m-%d}: {finding.hits} hits in {finding.windows} separate windows; it came true "
            f"in {finding.share:.1%}, with or without the condition in {finding.base_rate:.1%}; mean move "
            f"{finding.mean_move:+.2f} %; advantage in the older half {finding.halves[0]:+.0%}, in the newer half "
            f"{finding.halves[1]:+.0%}\n{verdict}. Past prices are no proof."
        )

    def watch(self, conn: sqlite3.Connection, pattern_id: str, experiment_id: str, lesson_id: str) -> str:
        patterns.watch(conn, pattern_id, experiment_id, lesson_id, self._standing(lesson_id), self._clock())
        return f"{pattern_id} is watched: whenever its condition is met, the script makes a forecast for {lesson_id}"

    def experiment(
        self,
        conn: sqlite3.Connection,
        question: str,
        hypothesis: str,
        idea: Idea,
        follows: str,
        forecasts: list[NewForecast],
    ) -> str:
        """The experiment and what belongs to it. What is refused is named and does not undo the rest.

        If the exchange fails, the rest is not tried: each failure can take half a minute.
        """
        if not self._looked_up:
            raise ExperimentRejected("check your questions with `known` first: the same may have been tried already")
        experiment_id = start_experiment(
            conn, self._run_id, question, hypothesis, idea, _optional(follows), self._clock()
        )
        lines, outage = [experiment_id], False
        for number, new in enumerate(forecasts, 1):
            if outage:
                lines.append(f"forecast {number} NOT TRIED: the exchange failed before")
                continue
            try:
                made = self.forecast(conn, experiment_id, **new.model_dump(exclude={"positions"}))
            except (*_REFUSALS, DaemonUnavailable, ToolError) as exc:
                without = ", so its positions were not opened" if new.positions else ""
                lines.append(f"forecast {number} REFUSED{without}: {_why(exc)}")
                outage = _is_outage(exc)
                continue
            lines.append(f"forecast {number}: {made}")
            forecast_id = json.loads(made)["forecast_id"]
            for position in new.positions:
                if outage:
                    lines.append(f"{position.direction} {position.market} NOT TRIED: the exchange failed before")
                    continue
                try:
                    lines.append(self.open_position(conn, forecast_id, position.market, position.order))
                except (*_REFUSALS, DaemonUnavailable, ToolError) as exc:
                    lines.append(f"{position.direction} {position.market} REFUSED: {_why(exc)}")
                    outage = _is_outage(exc)
        return "\n".join(lines)

    def conclude(self, conn: sqlite3.Connection, experiment_id: str, verdict: Verdict, learned: str) -> str:
        conclude(conn, self._run_id, experiment_id, verdict, learned, self._clock())
        return f"{experiment_id}: {verdict}"

    def experiments(self, conn: sqlite3.Connection, limit: int) -> str:
        return f"RUNNING\n{text.running_experiments(conn, limit)}\n\nCONCLUSIONS\n{text.conclusions(conn, limit)}"

    def research(self, conn: sqlite3.Connection, question: str, findings: str, sources: list[str]) -> str:
        note_research(conn, self._run_id, question, findings, sources, self._clock())
        return "noted"

    def forecast(
        self,
        conn: sqlite3.Connection,
        experiment_id: str,
        market: str,
        versus: str,
        move_pct: float,
        hours: int,
        probability: float,
        reasoning: str,
        lessons: list[str],
    ) -> str:
        move, other = _decimal(move_pct), _optional(versus)
        check_forecast(move, hours, probability, reasoning, lessons)
        require_open(conn, experiment_id)
        if other == market:
            raise ForecastRejected("a market cannot be compared with itself")
        ticker = self._ticker(market)
        check_price(ticker)
        price, now = ticker.last, self._clock()
        if other is not None:
            against = self._ticker(other)
            check_price(against)
            price /= against.last
        check_new(conn, self._run_id, market, other, move, hours, price, now, lessons, at_most=self._mode.max_forecasts)
        rate = self._base_rate(market, other, move, hours)
        forecast_id = make_forecast(
            conn,
            self._run_id,
            experiment_id,
            market,
            move,
            hours,
            probability,
            reasoning,
            lessons,
            price=price,
            base_rate=rate,
            now=now,
            versus=other,
        )
        due = conn.execute("select due_at from forecast where id = ?", (forecast_id,)).fetchone()[0]
        return json.dumps(
            {"forecast_id": forecast_id, "price": text.number(price), "base_rate": round(rate, 3), "due_at": due}
        )

    def open_position(self, conn: sqlite3.Connection, forecast_id: str, market: str, order: Order) -> str:
        now = self._clock()
        opened = positions.open_position(
            conn,
            self._run_id,
            self._mode,
            forecast_id,
            order,
            pair=self._pair(market),
            ticker=self._ticker(market),
            prices=latest_prices(conn),
            standing=strict(conn, self._standing),
            now=now,
        )
        cash = positions.account(conn, self._mode.name, latest_prices(conn), now).cash
        if opened.status == "waiting":
            return f"position {opened.id} waits for {text.number(opened.entry_level or 0)}; cash now {cash:.2f} USD"
        return (
            f"position {opened.id}: {opened.direction} {text.number(opened.volume)} {market} at "
            f"{text.number(opened.price)}, costs {opened.entry_costs:.2f} USD; cash now {cash:.2f} USD"
        )

    def close_position(self, conn: sqlite3.Connection, position_id: int) -> str:
        row = conn.execute("select market from position where id = ?", (position_id,)).fetchone()
        if row is None:
            raise OrderRejected(f"there is no position {position_id}")
        ticker = self._kraken.tickers([row["market"]])[row["market"]]
        fresh = History(self._kraken)  # a stop may have been reached a minute ago
        closed = positions.close_position(
            conn, self._run_id, fresh, self._mode.name, position_id, ticker, self._clock()
        )
        return f"position {position_id}: {closed.exit_reason}, {closed.pnl:+.2f} USD"

    def positions(self, conn: sqlite3.Connection) -> str:
        return text.positions(conn, self._mode.name, self._clock())

    def limits(self, conn: sqlite3.Connection, market: str) -> str:
        pair, now = self._pair(market), self._clock()
        smallest, largest = order_limits(
            pair, self._ticker(market), positions.opened_usd(conn, self._mode.name, market, now)
        )
        maker, taker = fees(positions.traded_usd(conn, self._mode.name, now))
        most = self._mode.max_leverage or pair.max_long
        short = f"up to x{min(pair.max_short, most)}" if pair.max_short else "not possible"
        return (
            f"{market}: size (usd x leverage) from {smallest:.2f} to {largest:.2f} USD (1 % of the daily volume, minus "
            f"what you opened within 24 hours and what waits); long up to x{min(pair.max_long, most)}, short {short}; "
            f"fees {maker * 100:.2f} % for a waiting limit order or target, {taker * 100:.2f} % otherwise; short or "
            f"with leverage {margin_rate(market) * 100:.2f} % of the size at the opening and every 4 hours"
        )

    def open_forecasts(self, conn: sqlite3.Connection, market: str, limit: int) -> str:
        return text.open_forecasts(conn, None if market == ALL else market, limit)

    def history(self, conn: sqlite3.Connection, limit: int) -> str:
        ended = text.closed_positions(conn, self._mode.name, limit)
        return f"SETTLED FORECASTS\n{text.forecasts(conn, limit)}\n\nENDED POSITIONS\n{ended}"

    def _pair(self, market: str) -> Pair:
        if self._pairs is None:
            self._pairs = allowed(self._kraken.pairs(), load_excluded(self._settings.markets_file))
        if market not in self._pairs:
            raise ToolError(f"{market!r} is not tradable here; use the markets tool to find coins")
        return self._pairs[market]

    def _ticker(self, market: str) -> Ticker:
        self._pair(market)
        return self._kraken.tickers([market])[market]

    def _base_rate(self, market: str, versus: str | None, move_pct: Decimal, hours: int) -> float:
        interval = history_interval(hours)
        candles = self._candles(market, interval)
        if versus is not None:
            candles = relation(candles, self._candles(versus, interval))
        return base_rate(candles, move_pct, hours)

    def _candles(self, market: str, interval: Interval) -> list[Candle]:
        self._pair(market)
        return self._history.candles(market, interval)


def build_server(desk: Desk) -> MCPServer:
    server = MCPServer(SERVER_NAME)

    async def run(action: Callable[[sqlite3.Connection], str]) -> str:
        return await anyio.to_thread.run_sync(lambda: desk.call(action))

    @server.tool()
    async def briefing() -> str:
        """The state of this run: mode, limits, account, and what needs an action. Call it in your first message."""
        return await run(desk.briefing)

    @server.tool(name="known")
    async def look_up(
        questions: Annotated[
            list[Annotated[str, Field(min_length=1, max_length=500)]],
            Field(min_length=1, max_length=20, description="All your questions of this run, in one call."),
        ],
    ) -> str:
        """What was already tried: for every question the closest earlier experiments and research notes, whether they
        run, are answered or had too few cases, and what came of them. Needed before the first experiment of a run."""
        return await run(lambda conn: desk.known(conn, questions))

    @server.tool()
    async def markets(
        sort: Annotated[Literal["volume", "gain", "loss"], Field(description="Order of the list.")],
        limit: Annotated[int, Field(ge=1, le=100, description="How many markets.")],
    ) -> str:
        """All coins you can trade, with the prices of the start of this run: the change since midnight UTC (not of 24
        hours, so it is small shortly after midnight), the volume of 24 hours, and whether they are calm or wild."""
        return await run(lambda conn: desk.markets(conn, sort, limit))

    @server.tool()
    async def candles(
        market: Market,
        interval: Annotated[Literal["1m", "15m", "1h", "1d"], Field(description="Length of a candle.")],
        limit: Annotated[int, Field(ge=1, le=200, description="How many of the latest candles.")],
    ) -> str:
        """Past prices of a market as CSV."""
        return await run(lambda conn: desk.candles(conn, market, interval, limit))

    @server.tool()
    async def activity(market: Market) -> str:
        """What other traders do right now: latest trades, who buys and sells, order book."""
        return await run(lambda conn: desk.activity(conn, market))

    @server.tool()
    async def derivatives(
        limit: Annotated[int, Field(ge=1, le=200, description="How many, the largest open interest first.")],
    ) -> str:
        """What traders of perpetual futures bet on: funding (positive: longs pay shorts), premium, open interest."""
        return await run(lambda conn: desk.derivatives(conn, limit))

    @server.tool()
    async def limits(market: Market) -> str:
        """For one market: the smallest and largest position, leverage, whether short is possible, and the costs."""
        return await run(lambda conn: desk.limits(conn, market))

    @server.tool()
    async def base_rate(market: Market, versus: Versus, move_pct: MovePct, hours: Hours) -> str:
        """How often the price was at least that far away after so many hours in the past. A forecast is only good if it
        beats this."""
        return await run(lambda conn: desk.base_rate(conn, market, versus, move_pct, hours))

    @server.tool()
    async def what_if(
        scope: Annotated[
            str, Field(description=f"A market such as BTC/USD, or '{MOST_TRADED}': the {patterns.TOP} most traded.")
        ],
        interval: Annotated[
            Literal["1h", "1d"], Field(description="Candles: 1h looks back 30 days, 1d about two years.")
        ],
        when: Annotated[list[Condition], Field(description="1 to 4 conditions that must all be met.")],
        move_pct: MovePct,
        hours: Annotated[int, Field(description="Horizon: 1 to 200 with 1h; 24, 48 … 720 with 1d.")],
    ) -> str:
        """Check an idea against past prices: what happened when these conditions were met? Quick and free, so use it
        a lot. It only sorts out bad ideas; proof comes from new forecasts."""
        return await run(lambda conn: desk.what_if(conn, scope, interval, when, move_pct, hours))

    @server.tool()
    async def watch(
        pattern_id: Annotated[str, Field(description="The pattern of `what_if` (pat_…).")],
        experiment_id: Annotated[str, Field(description="The experiment that the rule belongs to (exp_…).")],
        lesson_id: Annotated[str, Field(description="The lesson in the memory that says the same (lesson_…).")],
    ) -> str:
        """Let the script test a rule: it makes a forecast whenever the condition is met, in every later run."""
        return await run(lambda conn: desk.watch(conn, pattern_id, experiment_id, lesson_id))

    @server.tool()
    async def experiment(
        question: Annotated[str, Field(description="What happens if …? At most 500 characters.")],
        hypothesis: Annotated[str, Field(description="What you expect and why, so that it can turn out wrong.")],
        idea: Annotated[Idea, Field(description="The kind of idea; 'unusual' for what fits nowhere else.")],
        follows: Annotated[str, Field(description="The experiment whose result raised this question, or 'none'.")],
        forecasts: Annotated[
            list[NewForecast], Field(description="Its forecasts, each with its positions. [] if they come later.")
        ],
    ) -> str:
        """Start an experiment, with its forecasts and positions in the same call. Returns the ids, and what was refused
        and why: add that with `forecast` or `open_position`, never with a second experiment. After an error without
        ids, look at `experiments` before you try again."""
        return await run(lambda conn: desk.experiment(conn, question, hypothesis, idea, follows, forecasts))

    @server.tool()
    async def conclude(
        experiment_id: Annotated[str, Field(description="An experiment whose forecasts are all settled.")],
        verdict: Annotated[Verdict, Field(description="What the forecasts say about the hypothesis.")],
        learned: Annotated[str, Field(description="What you learned and what to try next, at most 500 characters.")],
    ) -> str:
        """End an experiment. It cannot be changed; a new experiment can follow it."""
        return await run(lambda conn: desk.conclude(conn, experiment_id, verdict, learned))

    @server.tool()
    async def experiments(limit: Annotated[int, Field(ge=1, le=50, description="How many of each.")]) -> str:
        """Your running experiments and your conclusions, newest first."""
        return await run(lambda conn: desk.experiments(conn, limit))

    @server.tool()
    async def research(
        question: Annotated[str, Field(description="The trading question that you researched.")],
        findings: Annotated[str, Field(description="What the sources say, at most 1500 characters.")],
        sources: Annotated[list[str], Field(description="The https addresses of the pages.")],
    ) -> str:
        """Note the result of the daily research. It is unchecked knowledge until your own forecasts tested it."""
        return await run(lambda conn: desk.research(conn, question, findings, sources))

    @server.tool()
    async def forecast(
        experiment_id: Annotated[str, Field(description="The experiment that it tests (exp_…).")],
        market: Market,
        versus: Versus,
        move_pct: MovePct,
        hours: Hours,
        probability: Probability,
        reasoning: WhyForecast,
        lessons: Lessons,
    ) -> str:
        """Add a forecast to an experiment that exists. It cannot be changed; it is settled with the price at its due
        time. The mode limits how many you can make in a run. One that says nearly the same as an open one is
        refused, and the refusal names it."""
        return await run(
            lambda conn: desk.forecast(
                conn, experiment_id, market, versus, move_pct, hours, probability, reasoning, lessons
            )
        )

    @server.tool()
    async def open_position(
        forecast_id: Annotated[str, Field(description="The open forecast that it rests on; it ends when that is due.")],
        market: PositionMarket,
        direction: Side,
        usd: Usd,
        leverage: Leverage,
        entry: EntryKind,
        entry_price: EntryPrice,
        stop_pct: StopPct,
        target_pct: TargetPct,
        trailing_pct: TrailingPct,
        reasoning: WhyOrder,
    ) -> str:
        """Open a position on a forecast that exists, with simulated money, or leave an order that waits. Several on one
        forecast are possible: two coins against each other, a ladder of limit orders, parts with different targets."""
        order = Order(direction, usd, leverage, entry, entry_price, stop_pct, target_pct, trailing_pct, reasoning)
        return await run(lambda conn: desk.open_position(conn, forecast_id, market, order))

    @server.tool()
    async def close_position(
        position_id: Annotated[int, Field(description="An open position or a waiting order of yours.")],
    ) -> str:
        """Close a position at the market price, or cancel a waiting order."""
        return await run(lambda conn: desk.close_position(conn, position_id))

    @server.tool(name="positions")
    async def list_positions() -> str:
        """Your account, open positions and waiting orders now, with the prices of the start of this run."""
        return await run(desk.positions)

    @server.tool()
    async def open_forecasts(
        market: Annotated[str, Field(description="A market such as BTC/USD, or 'all'.")],
        limit: Annotated[int, Field(ge=1, le=50, description="How many, the next due first.")],
    ) -> str:
        """Your forecasts that are not settled yet, also of earlier runs. Only to look up a certain one: `known` tells
        what is running, and a forecast that is nearly the same is refused."""
        return await run(lambda conn: desk.open_forecasts(conn, market, limit))

    @server.tool()
    async def history(limit: Annotated[int, Field(ge=1, le=40, description="How many of each.")]) -> str:
        """Your latest settled forecasts and ended positions, newest first."""
        return await run(lambda conn: desk.history(conn, limit))

    return server


def utc_now() -> datetime:
    return datetime.now(UTC)


def _why(exc: Exception) -> str:
    return "the memory does not answer" if isinstance(exc, DaemonUnavailable) else str(exc)


def _is_outage(exc: Exception) -> bool:
    return isinstance(exc, KrakenError) and not exc.unknown_market


def _optional(value: str) -> str | None:
    return None if value == NONE else value


def _decimal(value: float) -> Decimal:
    return Decimal(str(value))


def main() -> None:
    settings = load_settings()
    memory = DaemonClient(settings.memory_socket, TIMEOUT_S)
    run_id = int(os.environ[RUN_ENV])
    deadline = parse(os.environ[DEADLINE_ENV])
    desk = Desk(
        settings,
        run_id,
        settings.kraken(),
        reported_in(memory),
        standing_in(memory),
        embed_in(memory),
        utc_now,
        deadline,
    )
    build_server(desk).run("stdio")  # stdout carries the protocol: nothing else may print to it


if __name__ == "__main__":
    main()
