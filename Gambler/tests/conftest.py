"""Shared fixtures: books that are closed after the test."""

import sqlite3
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gambler.book import open_book, start_run

T0 = datetime(2027, 1, 1, tzinfo=UTC)
Opener = Callable[[Path], sqlite3.Connection]


@pytest.fixture
def opened() -> Iterator[Opener]:
    """``open_book`` that closes its connections after the test."""
    connections: list[sqlite3.Connection] = []

    def opener(path: Path) -> sqlite3.Connection:
        connections.append(open_book(path))
        return connections[-1]

    yield opener
    for conn in connections:
        conn.close()


@pytest.fixture
def book(opened: Opener, tmp_path: Path) -> sqlite3.Connection:
    """A book with run 1, started at ``T0``, and the experiment ``exp_1`` of the kind "trend"."""
    conn = opened(tmp_path / "gambler.db")
    start_run(conn, T0, "explorative")
    conn.execute("insert into experiment values ('exp_1', 1, 'What if?', 'It rises.', 'trend', null, ?)", (T0_TEXT,))
    return conn


T0_TEXT = "2027-01-01T00:00:00Z"
