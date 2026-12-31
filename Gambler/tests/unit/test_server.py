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

from gambler.book import finish_run, save_prices
from gambler.forecasts import Reported
from gambler.kraken import Kraken
from gambler.server import Desk, build_server, utc_now
from gambler.settings import Settings
from tests.conftest import T0
from tests.helpers import PRICE, FakeKraken

FORECAST: dict[str, Any] = {
    "market": "BTC/USD", "move_pct": 2.0, "hours": 4, "probability": 0.6, "reasoning": "why", "lessons": ["lesson_a"],
}  # fmt: skip
TOOLS = {"briefing", "markets", "candles", "activity", "limits", "base_rate", "forecast", "order", "history"}


@pytest.fixture
def kraken(book: sqlite3.Connection) -> FakeKraken:
    save_prices(book, 1, {"BTC/USD": PRICE, "ETH/USD": PRICE})
    book.execute("insert into value values (1, 'hold', 10000, 0.5, 0)")
    return FakeKraken(T0, USD="10000")


Call = Callable[..., Any]


@asynccontextmanager
async def tools(
    tmp_path: Path, kraken: FakeKraken, run_id: int = 1, reported: Reported = lambda _: set()
) -> AsyncIterator[Call]:
    """The tools through a real MCP client: the text of the answer, or an ``Error`` with its text."""
    settings = Settings(tmp_path, tmp_path, tmp_path / "daemon.sock")
    desk = Desk(settings, run_id, cast(Kraken, kraken), reported, lambda: kraken.now)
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


async def test_a_forecast_and_the_order_that_rests_on_it(tmp_path: Path, kraken: FakeKraken) -> None:
    async with tools(tmp_path, kraken) as call:
        made = json.loads(await call("forecast", **FORECAST))
        assert (made["price"], made["base_rate"], made["due_at"]) == ("50005", 0.01, "2027-01-01T04:00:00Z")
        order = {"market": "BTC/USD", "side": "buy", "usd": 1000.0, "reasoning": "why"}
        with pytest.raises(AssertionError, match="needs a forecast"):
            await call("order", **order, forecast_id="fc_other")
        answer = await call("order", **order, forecast_id=made["forecast_id"])
        assert answer.startswith("buy 0.0199") and "cash now 9000.00 USD" in answer
        history = await call("history", limit=5)
        assert "buy BTC/USD for 1000.00 USD" in history
        assert made["forecast_id"] in await call("briefing")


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
        assert "largest 10000.00 USD" in await call("limits", market="BTC/USD")
        assert (await call("base_rate", market="BTC/USD", move_pct=-1.0, hours=4)).endswith("in 1% of the past windows")
        kraken.trades = []
        assert "nobody is trading" in await call("activity", market="BTC/USD")


@pytest.mark.parametrize("market", ["USDT/USD", "NOSUCH/USD", "--help"])
async def test_other_markets_are_refused(tmp_path: Path, kraken: FakeKraken, market: str) -> None:
    async with tools(tmp_path, kraken) as call:
        for name, more in (
            ("candles", {"interval": "1h", "limit": 1}),
            ("activity", {}),
            ("limits", {}),
            ("base_rate", {"move_pct": 1.0, "hours": 1}),
            ("forecast", {**FORECAST}),
            ("order", {"side": "buy", "usd": 100.0, "forecast_id": "f", "reasoning": "r"}),
        ):
            with pytest.raises(AssertionError, match="not tradable"):
                await call(name, **{**more, "market": market})


async def test_a_failing_exchange_is_an_error_of_the_tool(tmp_path: Path, kraken: FakeKraken) -> None:
    async with tools(tmp_path, kraken) as call:
        made = json.loads(await call("forecast", **FORECAST))
        kraken.fail = ("no answer from kraken", True, False)
        with pytest.raises(AssertionError, match="not known yet"):
            await call("order", market="BTC/USD", side="buy", usd=100.0, forecast_id=made["forecast_id"], reasoning="r")
        assert "BTC/USD" in await call("markets", sort="loss", limit=5)


async def test_the_tools_end_with_the_run(tmp_path: Path, kraken: FakeKraken, book: sqlite3.Connection) -> None:
    finish_run(book, 1, T0, "failed")
    for run_id in (1, 99):
        async with tools(tmp_path, kraken, run_id) as call:
            with pytest.raises(AssertionError, match="run is over"):
                await call("forecast", **FORECAST)


async def test_without_the_memory_the_briefing_says_so(
    tmp_path: Path, kraken: FakeKraken, book: sqlite3.Connection
) -> None:
    def unavailable(lesson_id: str) -> None:
        raise DaemonUnavailable("x")

    from gambler.forecasts import settle_due

    async with tools(tmp_path, kraken, reported=unavailable) as call:
        await call("forecast", **FORECAST)
        kraken.now += timedelta(hours=5)
        settle_due(book, kraken, 1, kraken.now)
        with pytest.raises(AssertionError, match="memory service is unavailable"):
            await call("briefing")


def test_the_clock_is_utc() -> None:
    assert utc_now().utcoffset() == timedelta(0)
