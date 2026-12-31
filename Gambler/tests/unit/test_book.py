import sqlite3
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from gambler.book import finish_run, parse, save_prices, stamp, start_run, transaction
from gambler.kraken import Ticker
from tests.conftest import Opener

NOW = datetime(2027, 1, 1, 12, 0, 0, 999, tzinfo=UTC)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "gambler.db"


def add_forecast(conn: sqlite3.Connection, run_id: int) -> None:
    conn.execute(
        "insert into forecast values ('f1', ?, 'BTC/USD', '2', 24, 0.6, 0.3, '100', '2027-01-01T12:00:00Z', "
        "'2027-01-02T12:00:00Z', 'because')",
        (run_id,),
    )
    conn.execute("insert into forecast_lesson values ('f1', 'lesson_1')")


def test_reopening_keeps_everything(opened: Opener, path: Path) -> None:
    run_id = start_run(opened(path), NOW)
    row = opened(path).execute("select id, started_at, status from run").fetchone()
    assert tuple(row) == (run_id, "2027-01-01T12:00:00Z", "running")
    assert path.parent.stat().st_mode & 0o777 == 0o700


def test_a_book_of_another_version_is_refused(opened: Opener, path: Path) -> None:
    opened(path).execute("pragma user_version = 99")
    with pytest.raises(ValueError, match="version 99"):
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
        "update trade set price = '1'",
        "delete from trade",
    ],
)
def test_predictions_and_results_cannot_be_changed(opened: Opener, path: Path, statement: str) -> None:
    conn = opened(path)
    run_id = start_run(conn, NOW)
    add_forecast(conn, run_id)
    conn.execute("insert into settlement values ('f1', ?, '2027-01-02T12:30:00Z', '99', 0)", (run_id,))
    conn.execute(
        "insert into trade(run_id, forecast_id, market, side, usd, volume, reasoning, placed_at, status) "
        "values (?, 'f1', 'BTC/USD', 'buy', '10', '1', 'r', 'x', 'failed')",
        (run_id,),
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(statement)


def test_an_interrupted_run_is_closed_by_the_next_one(opened: Opener, path: Path) -> None:
    conn = opened(path)
    first = start_run(conn, NOW)
    second = start_run(conn, NOW)
    finish_run(conn, second, NOW, "done", session_id="s", tokens=5, cost_usd=0.5)
    rows = conn.execute("select id, status, reason, tokens from run order by id").fetchall()
    assert [tuple(row) for row in rows] == [(first, "failed", "interrupted", None), (second, "done", None, 5)]


def test_prices_are_saved_for_the_run(opened: Opener, path: Path) -> None:
    conn = opened(path)
    run_id = start_run(conn, NOW)
    save_prices(conn, run_id, {"BTC/USD": Ticker(Decimal(3), Decimal(1), Decimal(2), Decimal(9), Decimal(0))})
    assert tuple(conn.execute("select * from price").fetchone()) == (run_id, "BTC/USD", 3.0, 1.0, 2.0, 9.0, 0.0)


def test_a_failed_transaction_leaves_nothing(opened: Opener, path: Path) -> None:
    conn = opened(path)
    with pytest.raises(RuntimeError), transaction(conn):
        conn.execute("insert into run(started_at) values ('x')")
        raise RuntimeError
    assert conn.execute("select count(*) from run").fetchone()[0] == 0


def test_times_are_utc_and_come_back() -> None:
    assert parse(stamp(NOW)) == NOW.replace(microsecond=0)
