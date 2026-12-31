import sqlite3
from datetime import timedelta

from gambler.book import save_prices, start_run
from gambler.coverage import coverage, swings
from tests.conftest import T0
from tests.helpers import forecast, ticker
from tests.unit.test_briefing import place, prepare


def test_coins_are_compared_by_their_mean_move_over_the_last_days(book: sqlite3.Connection) -> None:
    moves = {"A/USD": (1, -1), "B/USD": (0, 4), "C/USD": (-9, 9), "D/USD": (3, -3), "E/USD": (5, 5), "F/USD": (2, 0)}
    long_ago = start_run(book, T0 - timedelta(days=8), "explorative")
    save_prices(book, long_ago, {market: ticker(1, 2_000_000, 50) for market in ("A/USD", "OLD/USD")})
    for i in range(2):
        run = start_run(book, T0 + timedelta(hours=i), "explorative")
        quotes = {market: ticker(1, 2_000_000, move[i]) for market, move in moves.items()}
        save_prices(book, run, {**quotes, "THIN/USD": ticker(1, 100, 0)})
    assert swings(book, T0 + timedelta(hours=2)) == {
        "A/USD": "calm", "F/USD": "calm", "B/USD": "medium", "D/USD": "medium", "E/USD": "wild", "C/USD": "wild",
    }  # fmt: skip


def test_without_prices_no_coin_has_a_kind(book: sqlite3.Connection) -> None:
    assert swings(book, T0) == {}


def test_gaps_are_shown(book: sqlite3.Connection) -> None:
    prepare(book, 1)
    whole = coverage(book, T0)
    assert whole.count("never") == 4 + 4 + 2 + 4 + 2 + 3 + 3 + 3 + 4

    first = forecast(book, T0, hours=4, move_pct=1)
    forecast(book, T0, hours=200, move_pct=-1, market="THIN/USD")
    forecast(book, T0, hours=5, by_rule=1)  # the script made it
    place(book, first, usd=200.0, stop_pct=5.0, trailing_pct=2.0)
    place(book, first, usd=1500.0, leverage=5, direction="short", entry="limit", entry_level=60000.0)
    assert coverage(book, T0).splitlines()[1:] == [
        "your forecasts",
        "  coins: calm 1, medium never, wild never, hardly traded 1",
        "  horizon: up to 4 h 1, up to 24 h never, up to 7 days never, longer 1",
        "  direction: up 1, down 1",
        "your positions",
        "  coins: calm 2, medium never, wild never, hardly traded never",
        "  direction: long 1, short 1",
        "  size: up to 2 % of the starting capital 1, up to 10 % never, more 1",
        "  leverage: none 1, x2 to x3 never, more than x3 1",
        "  entry: market 1, limit 1, stop never",
        "  exits: stop-loss 1, take-profit never, trailing stop 1, only the end of the forecast 1",
    ]
