import sqlite3
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from gambler.book import BookError, finish_run, latest_prices, parse, save_prices, stamp, start_run, transaction
from gambler.kraken import Ticker
from tests.conftest import Opener

NOW = datetime(2027, 1, 1, 12, 0, 0, 999, tzinfo=UTC)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "gambler.db"


def add_forecast(conn: sqlite3.Connection, run_id: int) -> None:
    conn.execute("insert into experiment values ('exp_1', ?, 'q', 'h', 'trend', null, 'x')", (run_id,))
    conn.execute(
        "insert into forecast values ('f1', ?, 'exp_1', 0, 'BTC/USD', null, '2', 24, 0.6, 0.3, '100', "
        "'2027-01-01T12:00:00Z', '2027-01-02T12:00:00Z', 'because')",
        (run_id,),
    )
    conn.execute("insert into forecast_lesson values ('f1', 'lesson_1')")


def test_reopening_keeps_everything(opened: Opener, path: Path) -> None:
    run_id = start_run(opened(path), NOW, "proven")
    row = opened(path).execute("select id, started_at, mode, status from run").fetchone()
    assert tuple(row) == (run_id, "2027-01-01T12:00:00Z", "proven", "running")
    assert path.parent.stat().st_mode & 0o777 == 0o700


def test_a_book_of_another_version_is_refused(opened: Opener, path: Path) -> None:
    opened(path).execute("pragma user_version = 99")
    with pytest.raises(BookError, match="version 99"):
        opened(path)


@pytest.mark.parametrize(
    "statement",
    [
        "update forecast set probability = 0.9",
        "delete from forecast",
        "update forecast_lesson set lesson_id = 'x'",
        "delete from forecast_lesson",
        "update settlement set came_true = 1",
        "delete from settlement",
        "update position set pnl = 1",
        "delete from position",
        "update pattern set promising = 1",
        "delete from pattern",
    ],
)
def test_predictions_and_results_cannot_be_changed(opened: Opener, path: Path, statement: str) -> None:
    conn = opened(path)
    run_id = start_run(conn, NOW, "proven")
    add_forecast(conn, run_id)
    conn.execute("insert into settlement values ('f1', ?, '2027-01-02T12:30:00Z', '99', 0)", (run_id,))
    conn.execute("insert into account(mode, started_at, hold_btc, hold_eth) values ('proven', 'x', 1, 1)")
    conn.execute(
        "insert into position(run_id, mode, forecast_id, reasoning, placed_at, market, direction, leverage, usd, "
        "entry, entry_level, maker, taker, half_spread, closes_at, checked_until, status, volume, entry_costs, pnl, "
        "ended_in) "
        "values (?, 'proven', 'f1', 'r', 'x', 'BTC/USD', 'long', 1, 10, 'limit', 1, 0, 0, 0, 'x', 'x', 'cancelled', "
        "0, 0, 0, ?)",
        (run_id, run_id),
    )
    conn.execute("insert into pattern values ('pat_1', ?, '{}', 20, 0.6, 0.5, 0, 'x')", (run_id,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(statement)


def test_an_interrupted_run_is_closed_by_the_next_one(opened: Opener, path: Path) -> None:
    conn = opened(path)
    first = start_run(conn, NOW, "proven")
    second = start_run(conn, NOW, "proven")
    finish_run(conn, second, NOW, "done", session_id="s", tokens=5, cost_usd=0.5)
    rows = conn.execute("select id, status, reason, tokens from run order by id").fetchall()
    assert [tuple(row) for row in rows] == [(first, "failed", "interrupted", None), (second, "done", None, 5)]


def test_prices_are_saved_for_the_run(opened: Opener, path: Path) -> None:
    conn = opened(path)
    run_id = start_run(conn, NOW, "proven")
    save_prices(conn, run_id, {"BTC/USD": Ticker(Decimal(3), Decimal(1), Decimal(2), Decimal(9), Decimal(0))})
    assert tuple(conn.execute("select * from price").fetchone()) == (run_id, "BTC/USD", 3.0, 1.0, 2.0, 9.0, 0.0)


def test_the_last_known_price_is_kept_when_a_market_closes(opened: Opener, path: Path) -> None:
    conn = opened(path)
    for prices in ({"BTC/USD": 1, "GONE/USD": 5}, {"BTC/USD": 2}):
        tickers = {
            name: Ticker(Decimal(p + 1), Decimal(p), Decimal(p), Decimal(9), Decimal(0)) for name, p in prices.items()
        }
        save_prices(conn, start_run(conn, NOW, "proven"), tickers)
    assert latest_prices(conn) == {"BTC/USD": (2, 3), "GONE/USD": (5, 6)}


def test_a_failed_transaction_leaves_nothing(opened: Opener, path: Path) -> None:
    conn = opened(path)
    with pytest.raises(RuntimeError), transaction(conn):
        conn.execute("insert into run(started_at, mode) values ('x', 'proven')")
        raise RuntimeError
    assert conn.execute("select count(*) from run").fetchone()[0] == 0


def test_times_are_utc_and_come_back() -> None:
    assert parse(stamp(NOW)) == NOW.replace(microsecond=0)
