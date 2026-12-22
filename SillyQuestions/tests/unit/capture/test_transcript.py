import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from itertools import count
from pathlib import Path

import pytest

from silly_questions.capture.transcript import TranscriptCapturer
from silly_questions.events.recorder import EventRecorder
from silly_questions.store.db import open_store
from silly_questions.write.service import WriteService

NOW = datetime(2026, 12, 22, tzinfo=UTC)
KEY = "sk-ant-" + "api03-" + "a" * 40


@pytest.fixture
def setup(tmp_path: Path) -> Iterator[tuple[sqlite3.Connection, TranscriptCapturer]]:
    conn = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    n = count()

    def new_id(prefix: str) -> str:
        return f"{prefix}{next(n)}"

    cap = TranscriptCapturer(
        conn,
        write=WriteService(conn, clock=lambda: NOW, new_id=new_id),
        events=EventRecorder(conn, clock=lambda: NOW, new_id=new_id),
    )
    yield conn, cap
    conn.close()


def offset(conn: sqlite3.Connection, session: str = "s") -> int | None:
    row = conn.execute("select byte_offset from capture_offset where session_id=?", (session,)).fetchone()
    return None if row is None else int(row[0])


def test_capture_is_incremental_idempotent_and_skips_partial_lines(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    _, cap = setup
    t = tmp_path / "t.jsonl"
    t.write_text('{"a":1}\n{"b":2}\n')
    assert cap.capture("s", t, None).new_bytes == len('{"a":1}\n{"b":2}\n')
    assert cap.capture("s", t, None).new_bytes == 0
    with t.open("a") as f:
        f.write('{"c":3}\n{"partial":')
    assert cap.capture("s", t, None).new_bytes == len('{"c":3}\n')


def test_missing_transcript_is_not_an_error(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    _, cap = setup
    result = cap.capture("s", tmp_path / "missing.jsonl", None)
    assert (result.new_bytes, result.capture_ids, result.skipped) == (0, (), False)


def test_capture_stores_redacted_content_with_protocol(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    t = tmp_path / "t.jsonl"
    t.write_text('{"text":"key ' + KEY + '"}\n')
    cap.capture("s", t, "final answer with " + KEY)
    contents = [r[0] for r in conn.execute("select content from raw_capture")]
    assert len(contents) == 2 and all(KEY not in c for c in contents)
    assert conn.execute(
        "select distinct actor, justification from protocol where operation='raw_capture'"
    ).fetchall() == [("hook", "automatic raw capture")]


def test_redaction_failure_fails_closed(setup, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup

    def broken(_: str) -> tuple[str, list[object]]:
        raise ValueError("scanner failure")

    monkeypatch.setattr("silly_questions.capture.transcript.redact", broken)
    t = tmp_path / "t.jsonl"
    t.write_text('{"a":1}\n')
    assert cap.capture("s", t, None).skipped
    assert conn.execute("select count(*) from raw_capture").fetchone()[0] == 0
    assert conn.execute("select count(*) from event where type='capture_skipped'").fetchone()[0] == 1
    assert offset(conn) is None


def test_snapshot_redaction_failure_writes_nothing_at_all(
    setup, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    from silly_questions.capture import transcript

    real = transcript.redact

    def flaky(text: str):  # type: ignore[no-untyped-def]
        if text.startswith("final"):
            raise ValueError("boom")
        return real(text)

    monkeypatch.setattr("silly_questions.capture.transcript.redact", flaky)
    t = tmp_path / "t.jsonl"
    t.write_text('{"a":1}\n')
    assert cap.capture("s", t, "final").skipped
    assert conn.execute("select count(*) from raw_capture").fetchone()[0] == 0
    assert offset(conn) is None
    reason = conn.execute("select reason from event where type='capture_skipped'").fetchone()[0]
    assert "ValueError" in reason


def test_truncated_transcript_captures_nothing_and_records_event(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    t = tmp_path / "t.jsonl"
    t.write_text('{"a":1}\n{"b":2}\n')
    cap.capture("s", t, None)
    t.write_text('{"a":1}\n')
    result = cap.capture("s", t, "final")
    assert result.skipped and result.new_bytes == 0
    assert conn.execute("select count(*) from raw_capture").fetchone()[0] == 1
    assert conn.execute("select reason from event where type='capture_skipped'").fetchone()[0] == (
        "transcript shorter than offset"
    )


def test_transcript_chunk_range_offset_and_redactions_json(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    t = tmp_path / "t.jsonl"
    line1 = '{"text":"first"}\n'
    line2 = '{"text":"key ' + KEY + '"}\n'
    t.write_text(line1)
    cap.capture("s", t, None)
    with t.open("a") as f:
        f.write(line2)
    result = cap.capture("s", t, None)
    assert len(result.capture_ids) == 1
    kind, start, end, reds = conn.execute(
        "select kind, byte_start, byte_end, redactions_json from raw_capture where id=?", (result.capture_ids[0],)
    ).fetchone()
    assert (kind, start, end) == ("transcript", len(line1), len(line1) + len(line2))
    assert json.loads(reds) == [
        {"kind": "anthropic_key", "start": line2.index(KEY), "end": line2.index(KEY) + len(KEY)}
    ]
    assert offset(conn) == len(line1) + len(line2)


def test_multibyte_offsets_are_bytes(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    t = tmp_path / "t.jsonl"
    t.write_bytes('{"text":"Größe"}\n'.encode())
    result = cap.capture("s", t, None)
    assert result.new_bytes == len('{"text":"Größe"}\n'.encode())
    assert offset(conn) == result.new_bytes


def test_invalid_utf8_is_replaced(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    t = tmp_path / "t.jsonl"
    t.write_bytes(b'{"text":"a\xff"}\n')
    cap.capture("s", t, None)
    assert "\ufffd" in conn.execute("select content from raw_capture").fetchone()[0]


def test_stop_snapshot_without_new_transcript_bytes_keeps_offset(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    t = tmp_path / "t.jsonl"
    t.write_text('{"a":1}\n')
    cap.capture("s", t, None)
    result = cap.capture("s", t, "The answer is here and that is all we need")
    assert result.new_bytes == 0 and len(result.capture_ids) == 1
    kind, start, end, lang = conn.execute(
        "select kind, byte_start, byte_end, language from raw_capture where id=?", (result.capture_ids[0],)
    ).fetchone()
    assert (kind, start, end, lang) == ("stop_snapshot", 8, 8, "en")
    assert offset(conn) == 8


def test_stop_snapshot_with_missing_transcript(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    result = cap.capture("s", tmp_path / "missing.jsonl", "snapshot only")
    assert result.new_bytes == 0 and len(result.capture_ids) == 1
    assert offset(conn) is None


@pytest.mark.parametrize("message", [None, "", "   \n"])
def test_empty_last_message_is_ignored(setup, tmp_path: Path, message: str | None) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    t = tmp_path / "t.jsonl"
    t.write_text('{"a":1}\n')
    result = cap.capture("s", t, message)
    assert len(result.capture_ids) == 1
    assert conn.execute("select count(*) from raw_capture where kind='stop_snapshot'").fetchone()[0] == 0


def test_only_partial_line_captures_nothing(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    t = tmp_path / "t.jsonl"
    t.write_text('{"partial":')
    result = cap.capture("s", t, None)
    assert result.new_bytes == 0 and result.capture_ids == ()
    assert conn.execute("select count(*) from raw_capture").fetchone()[0] == 0
