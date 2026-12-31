"""The book: runs, prices, experiments, forecasts and positions in one SQLite file."""

import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from gambler.kraken import Ticker

SCHEMA_VERSION = 2
BUSY_TIMEOUT_S = 10
RunStatus = Literal["done", "skipped", "limit", "failed"]
_SCHEMA = Path(__file__).with_name("schema.sql")
_TIME = "%Y-%m-%dT%H:%M:%SZ"


class BookError(Exception):
    """The file cannot be used."""


def stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime(_TIME)


def parse(text: str) -> datetime:
    return datetime.fromisoformat(text)


def open_book(path: Path) -> sqlite3.Connection:
    """Open the book, created if missing. Several processes may use it: the run and the agent's tool server."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_S, autocommit=True)
    try:
        _prepare(conn, path)
    except BaseException:
        conn.close()
        raise
    return conn


def _prepare(conn: sqlite3.Connection, path: Path) -> None:
    conn.row_factory = sqlite3.Row
    conn.execute("pragma journal_mode = wal")
    conn.execute("pragma foreign_keys = on")
    with transaction(conn):
        version = conn.execute("pragma user_version").fetchone()[0]
        if version == 0:
            for statement in _statements(_SCHEMA.read_text(encoding="utf-8")):
                conn.execute(statement)
            conn.execute(f"pragma user_version = {SCHEMA_VERSION}")
        elif version != SCHEMA_VERSION:
            raise BookError(
                f"{path} has version {version}, this code needs {SCHEMA_VERSION}; move it away to begin a new one"
            )


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("begin immediate")
    try:
        yield
    except BaseException:
        conn.execute("rollback")
        raise
    conn.execute("commit")


def start_run(conn: sqlite3.Connection, now: datetime, mode: str) -> int:
    """A new run. A run that never finished (crash, power cut) is closed as failed; the caller holds the run lock."""
    with transaction(conn):
        end_interrupted(conn, now)
        run_id = conn.execute("insert into run(started_at, mode) values (?, ?)", (stamp(now), mode)).lastrowid
    assert run_id is not None  # noqa: S101 - an insert always has one
    return run_id


def end_interrupted(conn: sqlite3.Connection, now: datetime) -> bool:
    """Whether there was a run that never finished; the caller holds the run lock."""
    found = conn.execute(
        "update run set status = 'failed', reason = 'interrupted', finished_at = ? where status = 'running'",
        (stamp(now),),
    )
    return found.rowcount > 0


def finish_run(
    conn: sqlite3.Connection,
    run_id: int,
    now: datetime,
    status: RunStatus,
    reason: str | None = None,
    *,
    session_id: str | None = None,
    tokens: int | None = None,
    cost_usd: float | None = None,
) -> None:
    conn.execute(
        "update run set finished_at = ?, status = ?, reason = ?, session_id = ?, tokens = ?, cost_usd = ? where id = ?",
        (stamp(now), status, reason, session_id, tokens, cost_usd, run_id),
    )


def save_prices(conn: sqlite3.Connection, run_id: int, tickers: Mapping[str, Ticker]) -> None:
    with transaction(conn):
        conn.executemany(
            "insert into price(run_id, market, ask, bid, last, volume_usd, change_pct) values (?, ?, ?, ?, ?, ?, ?)",
            [
                (run_id, market, float(t.ask), float(t.bid), float(t.last), float(t.volume_usd), float(t.change_pct))
                for market, t in tickers.items()
            ],
        )


def latest_prices(conn: sqlite3.Connection) -> dict[str, tuple[float, float]]:
    """The last known bid and ask of every market, also of one that has closed since."""
    rows = conn.execute(
        "select market, bid, ask from price where (market, run_id) in "
        "(select market, max(run_id) from price group by market)"
    )
    return {market: (bid, ask) for market, bid, ask in rows}


def _statements(script: str) -> Iterator[str]:
    """The statements of ``script``. Not ``executescript``: it would commit the surrounding transaction."""
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            yield statement
            statement = ""
