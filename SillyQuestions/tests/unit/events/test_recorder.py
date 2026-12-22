import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from itertools import count
from pathlib import Path
from typing import Any

import pytest

from silly_questions.events.recorder import EventRecorder
from silly_questions.store.db import open_store

NOW = datetime(2026, 12, 22, 10, 30, 5, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    yield c
    c.close()


def recorder(conn: sqlite3.Connection) -> EventRecorder:
    n = count()
    return EventRecorder(conn, clock=lambda: NOW, new_id=lambda p: f"{p}{next(n)}")


def test_record_writes_all_fields(conn: sqlite3.Connection) -> None:
    recorder(conn).record(
        "scored",
        session_id="sess",
        item_id="i",
        question_id="q",
        rank=2,
        score=0.5,
        reason="why",
        payload={"k": 1},
        run_kind="evaluation",
    )
    row = conn.execute(
        "select id, at, type, session_id, item_id, question_id, rank, score, reason, payload_json, run_kind from event"
    ).fetchone()
    assert row == ("ev_0", "2026-12-22T10:30:05Z", "scored", "sess", "i", "q", 2, 0.5, "why", '{"k": 1}', "evaluation")


def test_record_defaults(conn: sqlite3.Connection) -> None:
    recorder(conn).record("returned")
    row = conn.execute("select session_id, item_id, payload_json, run_kind from event").fetchone()
    assert row == (None, None, "{}", "real")


def test_non_utc_clock_is_converted_to_utc(conn: sqlite3.Connection) -> None:
    local = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone(timedelta(hours=2)))
    EventRecorder(conn, clock=lambda: local, new_id=lambda p: p + "x").record("returned")
    assert conn.execute("select at from event").fetchone()[0] == "2026-12-22T10:00:00Z"


def test_valid_feedback_is_accepted(conn: sqlite3.Connection) -> None:
    recorder(conn).record("feedback", payload={"helped": "neutral", "verification": "human"})
    payload = json.loads(conn.execute("select payload_json from event").fetchone()[0])
    assert payload == {"helped": "neutral", "verification": "human"}


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {"helped": "yes"},
        {"helped": "yes", "verification": "self", "extra": 1},
        {"helped": "maybe", "verification": "self"},
        {"helped": "yes", "verification": "telepathy"},
    ],
)
def test_invalid_feedback_raises_and_writes_nothing(conn: sqlite3.Connection, payload: dict[str, Any] | None) -> None:
    with pytest.raises(ValueError):
        recorder(conn).record("feedback", payload=payload)
    assert conn.execute("select count(*) from event").fetchone()[0] == 0


def test_invalid_type_raises(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="event type"):
        recorder(conn).record("nope")  # type: ignore[arg-type]
    assert conn.execute("select count(*) from event").fetchone()[0] == 0


def test_invalid_run_kind_raises(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="run kind"):
        recorder(conn).record("returned", run_kind="staging")  # type: ignore[arg-type]
    assert conn.execute("select count(*) from event").fetchone()[0] == 0


def test_record_joins_outer_transaction(conn: sqlite3.Connection) -> None:
    conn.execute("begin")
    recorder(conn).record("returned")
    conn.execute("rollback")
    assert conn.execute("select count(*) from event").fetchone()[0] == 0
