import json
import sqlite3
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from mcp import Client
from silly_questions.daemon.client import DaemonUnavailable

from gambler.book import finish_run, latest_prices, save_prices
from gambler.forecasts import Reported
from gambler.known import Embed
from gambler.kraken import Kraken, KrakenError
from gambler.memory import Standing
from gambler.positions import open_account
from gambler.server import Desk, build_server, utc_now
from gambler.settings import Settings
from tests.conftest import T0
from tests.helpers import PRICE, FakeKraken, by_words, forecast, pair

FORECAST: dict[str, Any] = {
    "experiment_id": "exp_1", "market": "BTC/USD", "versus": "none", "move_pct": 2.0, "hours": 4, "probability": 0.6,
    "reasoning": "why", "lessons": ["lesson_a"],
}  # fmt: skip
POSITION: dict[str, Any] = {
    "market": "BTC/USD", "direction": "long", "usd": 1000.0, "leverage": 1, "entry": "market", "entry_price": 0.0,
    "stop_pct": 5.0, "target_pct": 0.0, "trailing_pct": 0.0, "reasoning": "why",
}  # fmt: skip
EXPERIMENT: dict[str, Any] = {
    "question": "What if?", "hypothesis": "h", "idea": "unusual", "follows": "exp_1", "forecasts": [],
}  # fmt: skip
RISEN = {"signal": "change", "candles": 1, "op": "at_least", "value": 1.0}
TOOLS = {
    "briefing", "known", "markets", "candles", "activity", "derivatives", "limits", "base_rate", "what_if", "watch",
    "experiment", "conclude", "experiments", "research", "forecast", "open_forecasts", "open_position",
    "close_position", "positions", "history",
}  # fmt: skip


@pytest.fixture
def kraken(book: sqlite3.Connection) -> FakeKraken:
    save_prices(book, 1, {"BTC/USD": PRICE, "ETH/USD": PRICE})
    open_account(book, "explorative", latest_prices(book), T0)
    return FakeKraken(T0)


Call = Callable[..., Any]


@asynccontextmanager
async def tools(
    tmp_path: Path,
    kraken: FakeKraken,
    run_id: int = 1,
    reported: Reported = lambda _: set(),
    standing: Standing = lambda _: "open",
    embed: Embed = by_words,
    looked_up: bool = True,
) -> AsyncIterator[Call]:
    """The tools through a real MCP client: the text of the answer, or an ``Error`` with its text."""
    settings = Settings(tmp_path, tmp_path, tmp_path / "daemon.sock", tmp_path / "memory.db")
    desk = Desk(
        settings,
        run_id,
        cast(Kraken, kraken),
        reported,
        standing,
        embed,
        lambda: kraken.now,
        T0 + timedelta(minutes=20),
    )
    if looked_up:  # most tests are about something else
        desk.call(lambda conn: desk.known(conn, ["What if?"]))
    async with Client(build_server(desk)) as client:

        async def call(name: str, **arguments: Any) -> str:
            result = await client.call_tool(name, arguments)
            answer = str(cast(Any, result.content[0]).text)
            if result.is_error:
                raise AssertionError(answer)
            return answer

        call.client = client  # type: ignore[attr-defined]
        yield call


async def test_the_agent_gets_exactly_these_tools(tmp_path: Path, kraken: FakeKraken) -> None:
    async with tools(tmp_path, kraken) as call:
        listed = (await call.client.list_tools()).tools  # type: ignore[attr-defined]
    assert {tool.name for tool in listed} == TOOLS
    for tool in listed:
        assert tool.description
        assert set(tool.input_schema.get("properties", {})) == set(tool.input_schema.get("required", []))


async def test_a_misspelt_argument_is_an_error(tmp_path: Path, kraken: FakeKraken) -> None:
    async with tools(tmp_path, kraken) as call:
        arguments = {**FORECAST, "lesson": FORECAST["lessons"]}
        del arguments["lessons"]
        with pytest.raises(AssertionError, match="lessons"):
            await call("forecast", **arguments)


async def test_an_experiment_from_the_question_to_the_position(tmp_path: Path, kraken: FakeKraken) -> None:
    async with tools(tmp_path, kraken) as call:
        experiment = await call("experiment", **EXPERIMENT)
        made = json.loads(await call("forecast", **{**FORECAST, "experiment_id": experiment}))
        assert (made["price"], made["base_rate"], made["due_at"]) == ("50005", 0.01, "2027-01-01T04:00:00Z")
        assert made["forecast_id"] in await call("open_forecasts", market="all", limit=50)
        assert await call("open_forecasts", market="ETH/USD", limit=50) == "none"
        with pytest.raises(AssertionError, match=f"open already: {made['forecast_id']}"):
            await call("forecast", **FORECAST)
        with pytest.raises(AssertionError, match="needs a forecast"):
            await call("open_position", **POSITION, forecast_id="fc_other")
        answer = await call("open_position", **POSITION, forecast_id=made["forecast_id"])
        assert answer.startswith("position 1: long 0.0198") and "cash now 9000.00 USD" in answer
        waiting = {**POSITION, "entry": "limit", "entry_price": 49000.0, "forecast_id": made["forecast_id"]}
        assert await call("open_position", **waiting) == "position 2 waits for 49000; cash now 8000.00 USD"
        assert "position 2: long BTC/USD" in await call("positions")
        assert "to 8000.00 USD" in await call("limits", market="BTC/USD")
        kraken.now = T0 + timedelta(minutes=10)
        assert (await call("close_position", position_id=1)).startswith("position 1: closed by the agent, -")
        with pytest.raises(AssertionError, match="no position 9"):
            await call("close_position", position_id=9)
        assert "closed by the agent" in await call("history", limit=5)
        assert "open positions: 0, waiting orders: 1" in await call("briefing")
        assert f"{experiment} [unusual] after exp_1" in await call("experiments", limit=5)
        with pytest.raises(AssertionError, match="not settled yet"):
            await call("conclude", experiment_id=experiment, verdict="holds", learned="x")
        assert await call("conclude", experiment_id="exp_1", verdict="unclear", learned="Nothing.") == "exp_1: unclear"


def new_forecast(*positions: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {**{k: v for k, v in FORECAST.items() if k != "experiment_id"}, "positions": list(positions), **more}


async def test_an_experiment_takes_its_forecasts_and_positions_along(
    tmp_path: Path, kraken: FakeKraken, book: sqlite3.Connection
) -> None:
    waiting = {**POSITION, "entry": "limit", "entry_price": 49000.0, "target_pct": 3.0, "trailing_pct": 2.0}
    forecasts = [new_forecast(POSITION, waiting), new_forecast(market="ETH/USD")]
    async with tools(tmp_path, kraken) as call:
        lines = (await call("experiment", **{**EXPERIMENT, "forecasts": forecasts})).splitlines()
    assert lines[0].startswith("exp_")
    first, second = (json.loads(line.split(": ", 1)[1])["forecast_id"] for line in (lines[1], lines[4]))
    assert lines[2].startswith("position 1: long 0.0198")
    assert lines[3] == "position 2 waits for 49000; cash now 8000.00 USD"
    made = book.execute("select id, experiment_id, market from forecast order by market").fetchall()
    assert [tuple(row) for row in made] == [(first, lines[0], "BTC/USD"), (second, lines[0], "ETH/USD")]
    placed = book.execute("select forecast_id, stop_pct, target_pct, trailing_pct from position order by id").fetchall()
    assert [tuple(row) for row in placed] == [(first, 5, None, None), (first, 5, 3, 2)]


async def test_what_is_refused_does_not_undo_the_rest_of_the_experiment(
    tmp_path: Path, kraken: FakeKraken, book: sqlite3.Connection
) -> None:
    forecasts = [
        new_forecast({**POSITION, "usd": 1.0}, {**POSITION, "market": "NOSUCH/USD"}, POSITION),
        new_forecast(POSITION),
        new_forecast(market="USDT/USD"),
        new_forecast(market="ETH/USD"),
    ]
    async with tools(tmp_path, kraken) as call:
        lines = (await call("experiment", **{**EXPERIMENT, "forecasts": forecasts})).splitlines()
    assert lines[2].startswith("long BTC/USD REFUSED: ")
    assert lines[3].startswith("long NOSUCH/USD REFUSED: 'NOSUCH/USD' is not tradable")
    assert lines[4].startswith("position 1: long")
    assert lines[5].startswith("forecast 2 REFUSED, so its positions were not opened: ") and "open already" in lines[5]
    assert lines[6].startswith("forecast 3 REFUSED: 'USDT/USD' is not tradable")
    assert lines[7].startswith("forecast 4: {")
    assert book.execute("select count(*) from forecast").fetchone()[0] == 2
    assert book.execute("select count(*) from position").fetchone()[0] == 1


async def test_a_failing_exchange_is_not_asked_again_for_the_rest_of_an_experiment(
    tmp_path: Path, kraken: FakeKraken, book: sqlite3.Connection
) -> None:
    kraken.broken["BTC/USD"] = KrakenError("no answer")
    forecasts = [new_forecast(POSITION), new_forecast(market="ETH/USD")]
    async with tools(tmp_path, kraken) as call:
        lines = (await call("experiment", **{**EXPERIMENT, "forecasts": forecasts})).splitlines()
        assert lines[1:] == [
            "forecast 1 REFUSED, so its positions were not opened: no answer",
            "forecast 2 NOT TRIED: the exchange failed before",
        ]
        kraken.broken["BTC/USD"] = KrakenError("Unknown asset pair")
        lines = (await call("experiment", **{**EXPERIMENT, "forecasts": forecasts})).splitlines()
        assert lines[2].startswith("forecast 2: {")
        kraken.broken.clear()
        answers = iter([{"BTC/USD": PRICE}])

        def failing(names: Any) -> Any:
            for answer in answers:
                return answer
            raise KrakenError("no answer")

        kraken.tickers = failing  # type: ignore[method-assign]
        forecasts = [new_forecast(POSITION, POSITION), new_forecast(market="ETH/USD")]
        lines = (await call("experiment", **{**EXPERIMENT, "forecasts": forecasts})).splitlines()
    assert lines[2:] == [
        "long BTC/USD REFUSED: no answer",
        "long BTC/USD NOT TRIED: the exchange failed before",
        "forecast 2 NOT TRIED: the exchange failed before",
    ]
    assert book.execute("select count(*) from position").fetchone()[0] == 0


async def test_a_misspelt_argument_of_a_forecast_stores_nothing(
    tmp_path: Path, kraken: FakeKraken, book: sqlite3.Connection
) -> None:
    async with tools(tmp_path, kraken) as call:
        for wrong in (new_forecast(lesson=[]), new_forecast({**POSITION, "stop": 5.0})):
            with pytest.raises(AssertionError, match="[Ee]xtra"):
                await call("experiment", **{**EXPERIMENT, "forecasts": [wrong]})
    assert book.execute("select count(*) from experiment").fetchone()[0] == 1


async def test_two_coins_against_each_other(tmp_path: Path, kraken: FakeKraken) -> None:
    kraken.at = lambda market, end: 200 if market == "ETH/USD" else 100
    async with tools(tmp_path, kraken) as call:
        rate = await call("base_rate", market="ETH/USD", versus="BTC/USD", move_pct=1.0, hours=4)
        assert rate.startswith("ETH/USD versus BTC/USD was at least +1 % away after")
        made = json.loads(await call("forecast", **{**FORECAST, "market": "ETH/USD", "versus": "BTC/USD"}))
        assert made["price"] == "1"
        short = {**POSITION, "direction": "short", "forecast_id": made["forecast_id"]}
        assert (await call("open_position", **short)).startswith("position 1: short")
        with pytest.raises(AssertionError, match="with itself"):
            await call("forecast", **{**FORECAST, "versus": "BTC/USD"})
        with pytest.raises(AssertionError, match="unknown experiment"):
            await call("forecast", **{**FORECAST, "experiment_id": "exp_x"})


async def test_an_idea_is_checked_against_the_past_and_becomes_a_watched_rule(
    tmp_path: Path, kraken: FakeKraken, book: sqlite3.Connection
) -> None:
    kraken.at = lambda market, end: {0: 100, 1: 102, 2: 104}[int(end.timestamp() // 3600) % 3]
    question = {"interval": "1h", "when": [{**RISEN, "value": 2.0}], "move_pct": 1.9, "hours": 1}
    async with tools(tmp_path, kraken) as call:
        answer = await call("what_if", scope="top20", **question)
        assert "PROMISING" in answer and "in 239 separate windows; it came true in 100.0%" in answer
        pattern_id = answer.split()[0]
        assert "is watched" in await call("watch", pattern_id=pattern_id, experiment_id="exp_1", lesson_id="lesson_a")
        assert "not convincing" in await call("what_if", scope="ETH/USD", **{**question, "move_pct": -1.0})
        nothing = await call("what_if", scope="ETH/USD", **{**question, "when": [{**RISEN, "value": 50.0}]})
        assert nothing.endswith("never happened in the past prices")
        with pytest.raises(AssertionError, match="1 to 4 conditions"):
            await call("what_if", scope="ETH/USD", **{**question, "when": []})
        with pytest.raises(AssertionError, match="[Ee]xtra"):
            await call("what_if", scope="ETH/USD", **{**question, "when": [{**RISEN, "coin": "BTC"}]})
    assert book.execute("select count(*) from pattern").fetchone()[0] == 2


async def test_a_memory_that_does_not_answer_is_an_error_of_the_tool(tmp_path: Path, kraken: FakeKraken) -> None:
    def unavailable(lesson_id: str) -> None:
        raise DaemonUnavailable("x")

    async with tools(tmp_path, kraken, standing=unavailable) as call:
        with pytest.raises(AssertionError, match="memory does not answer"):
            await call("watch", pattern_id="pat_1", experiment_id="exp_1", lesson_id="lesson_a")


async def test_a_rare_event_has_a_base_rate_that_the_memory_accepts(tmp_path: Path, kraken: FakeKraken) -> None:
    kraken.at = lambda market, end: 110 if int(end.timestamp() // 3600) % 300 == 0 else 100
    question = {"interval": "1h", "when": [{**RISEN, "value": -99.0}], "move_pct": 5.0, "hours": 1}
    async with tools(tmp_path, kraken) as call:
        assert "with or without the condition in 1.0%" in await call("what_if", scope="BTC/USD", **question)


async def test_an_experiment_with_a_conclusion_takes_no_forecast(
    tmp_path: Path, kraken: FakeKraken, book: sqlite3.Connection
) -> None:
    book.execute("insert into conclusion values ('exp_1', 1, 'fails', 'no', 'x')")
    async with tools(tmp_path, kraken) as call:
        with pytest.raises(AssertionError, match="conclusion already"):
            await call("forecast", **FORECAST)


async def test_shortly_before_the_end_every_answer_says_so(tmp_path: Path, kraken: FakeKraken) -> None:
    async with tools(tmp_path, kraken) as call:
        kraken.now = T0 + timedelta(minutes=13)
        assert "minutes left" not in await call("markets", sort="volume", limit=1)
        kraken.now = T0 + timedelta(minutes=15)
        assert (await call("markets", sort="volume", limit=1)).endswith(
            "5 minutes left: report to the memory now, then end"
        )


async def test_no_experiment_before_the_questions_were_checked(tmp_path: Path, kraken: FakeKraken) -> None:
    async with tools(tmp_path, kraken, looked_up=False) as call:
        with pytest.raises(AssertionError, match="check your questions with `known` first"):
            await call("experiment", **EXPERIMENT)
        assert "exp_1 [trend]" in await call("known", questions=["What if?"])
        assert (await call("experiment", **EXPERIMENT)).startswith("exp_")


async def test_a_silent_memory_does_not_stop_the_experiments(tmp_path: Path, kraken: FakeKraken) -> None:
    def silent(texts: Any) -> Any:
        raise DaemonUnavailable("x")

    async with tools(tmp_path, kraken, embed=silent, looked_up=False) as call:
        with pytest.raises(AssertionError, match="memory does not answer"):
            await call("known", questions=["What if?"])
        assert (await call("experiment", **EXPERIMENT)).startswith("exp_")


async def test_research_is_noted(tmp_path: Path, kraken: FakeKraken) -> None:
    async with tools(tmp_path, kraken) as call:
        assert await call("research", question="q", findings="f", sources=["https://a.example"]) == "noted"
        assert "DAILY RESEARCH" not in await call("briefing")


async def test_the_mode_of_the_run_limits_what_the_agent_can_do(
    tmp_path: Path, kraken: FakeKraken, book: sqlite3.Connection
) -> None:
    book.execute("update run set mode = 'defensive'")
    open_account(book, "defensive", latest_prices(book), T0)
    for i in range(5):
        forecast(book, T0, market=f"C{i}/USD")
    rests_on = forecast(book, T0, by_rule=True)
    async with tools(tmp_path, kraken) as call:
        assert "MODE defensive" in await call("briefing")
        assert "long up to x1, short up to x1" in await call("limits", market="BTC/USD")
        with pytest.raises(AssertionError, match="no more than 5"):
            await call("forecast", **{**FORECAST, "market": "ETH/USD"})
        with pytest.raises(AssertionError, match="10% of the account"):
            await call("open_position", **{**POSITION, "usd": 1500.0}, forecast_id=rests_on)


async def test_a_market_that_cannot_be_sold_short(tmp_path: Path, kraken: FakeKraken) -> None:
    kraken.pairs = lambda: {"BTC/USD": pair(max_long=1, max_short=0)}  # type: ignore[method-assign]
    async with tools(tmp_path, kraken) as call:
        assert "long up to x1, short not possible" in await call("limits", market="BTC/USD")


async def test_observing(tmp_path: Path, kraken: FakeKraken) -> None:
    async with tools(tmp_path, kraken) as call:
        assert (await call("markets", sort="volume", limit=1)).startswith("BTC/USD: 50005 (+1.00 %)")
        candles = (await call("candles", market="BTC/USD", interval="1h", limit=2)).splitlines()
        assert candles[1:] == [
            "2026-12-31T23:00Z,50005,50005,50005,50005,1",
            "2027-01-01T00:00Z,50005,50005,50005,50005,1",
        ]
        activity = await call("activity", market="BTC/USD")
        assert "bought by takers: 50,010 USD, sold by takers: 100,000 USD" in activity
        assert "largest trades: sell 100,000 USD at 50000; buy 50,010 USD at 50010" in activity
        assert "from 10.00 to 10000.00 USD" in await call("limits", market="BTC/USD")
        rate = await call("base_rate", market="BTC/USD", versus="none", move_pct=-1.0, hours=4)
        assert rate == "BTC/USD was at least -1 % away after 4 h in 1.0% of the past windows"
        assert await call("derivatives", limit=1) == (
            "BTC: funding +0.030 % a day, future +0.100 % above the coin, open interest 9,000,000,000 USD"
        )
        kraken.trades = []
        assert "nobody is trading" in await call("activity", market="BTC/USD")


@pytest.mark.parametrize("market", ["USDT/USD", "NOSUCH/USD", "--help"])
async def test_other_markets_are_refused(tmp_path: Path, kraken: FakeKraken, market: str) -> None:
    async with tools(tmp_path, kraken) as call:
        for name, more in (
            ("candles", {"interval": "1h", "limit": 1}),
            ("activity", {}),
            ("limits", {}),
            ("base_rate", {"versus": "none", "move_pct": 1.0, "hours": 1}),
            ("forecast", {**FORECAST}),
            ("open_position", {**POSITION, "forecast_id": "f"}),
        ):
            with pytest.raises(AssertionError, match="not tradable"):
                await call(name, **{**more, "market": market})
        with pytest.raises(AssertionError, match="not tradable"):
            await call("forecast", **{**FORECAST, "versus": market})
        with pytest.raises(AssertionError, match="not tradable"):
            await call("what_if", scope=market, interval="1h", when=[RISEN], move_pct=1.0, hours=1)


async def test_a_failing_exchange_is_an_error_of_the_tool(tmp_path: Path, kraken: FakeKraken) -> None:
    kraken.broken["BTC/USD"] = KrakenError("no answer from kraken")
    async with tools(tmp_path, kraken) as call:
        with pytest.raises(AssertionError, match="no answer from kraken"):
            await call("candles", market="BTC/USD", interval="15m", limit=5)
        assert "BTC/USD" in await call("markets", sort="loss", limit=5)


async def test_the_tools_end_with_the_run(tmp_path: Path, kraken: FakeKraken, book: sqlite3.Connection) -> None:
    finish_run(book, 1, T0, "failed")
    for run_id in (1, 99):
        async with tools(tmp_path, kraken, run_id, looked_up=False) as call:
            with pytest.raises(AssertionError, match="run is over"):
                await call("forecast", **FORECAST)


def test_the_clock_is_utc() -> None:
    assert utc_now().utcoffset() == timedelta(0)
