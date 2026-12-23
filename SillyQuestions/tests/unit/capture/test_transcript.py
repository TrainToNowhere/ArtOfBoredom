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


def test_request_dumps_are_dropped_but_the_range_covers_them(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    t = tmp_path / "t.jsonl"
    lines = [
        '{"type":"user","message":{"content":"convert"}}\n',
        '{"type":"api-request","sessionId":"s","system":"long system prompt"}\n',
        '{"type":"api-request-blob","text":"context with personal data"}\n',
        '{"type":"assistant","message":{"content":"done"}}\n',
        "not json\n",
        "[1, 2]\n",
    ]
    t.write_text("".join(lines))
    cap.capture("s", t, None)
    content, start, end = conn.execute("select content, byte_start, byte_end from raw_capture").fetchone()
    assert content == lines[0] + lines[3] + lines[4] + lines[5]
    assert (start, end) == (0, len("".join(lines)))
    assert offset(conn) == len("".join(lines))


def test_a_block_of_request_dumps_only_waits_for_conversation(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    t = tmp_path / "t.jsonl"
    dump = '{"type":"api-request","system":"x"}\n'
    t.write_text(dump)
    result = cap.capture("s", t, None)
    assert result.capture_ids == () and offset(conn) is None
    with t.open("a") as f:
        f.write('{"type":"user","message":{"content":"hi"}}\n')
    cap.capture("s", t, None)
    content, start = conn.execute("select content, byte_start from raw_capture").fetchone()
    assert content == '{"type":"user","message":{"content":"hi"}}\n' and start == 0


def test_only_conversation_entries_are_kept(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    t = tmp_path / "t.jsonl"
    kept = [
        '{"type":"user","message":{"content":"q"}}\n',
        '{"type":"assistant","message":{"content":"a"}}\n',
        '{"type":"system","content":"compacted"}\n',
        '{"type":"summary","summary":"s"}\n',
        '{"no_type":true}\n',
    ]
    dropped = [
        '{"type":"attachment","attachment":{"type":"credential_org","org":"x"}}\n',
        '{"type":"tools-used","tools":["Bash"]}\n',
        '{"type":"last-prompt","prompt":"q"}\n',
    ]
    t.write_text(kept[0] + dropped[0] + kept[1] + dropped[1] + kept[2] + dropped[2] + kept[3] + kept[4])
    cap.capture("s", t, None)
    assert conn.execute("select content from raw_capture").fetchone()[0] == "".join(kept)


def _base64_block(kind: str, media_type: str | None, data: str) -> dict[str, object]:
    source: dict[str, object] = {"type": "base64", "data": data}
    if media_type is not None:
        source["media_type"] = media_type
    return {"type": kind, "source": source}


def test_base64_sources_are_replaced_by_a_placeholder(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    screenshot = _base64_block("image", "image/png", "iVBORw0KGgo" * 200)
    pdf = _base64_block("document", "application/pdf", "JVBERi0x" * 200)
    untyped = _base64_block("image", None, "R0lGODlh" * 200)
    entry = {
        "type": "user",
        "message": {
            "content": [{"type": "tool_result", "content": [{"type": "text", "text": "Größe"}, screenshot]}, pdf]
        },
        "toolUseResult": [screenshot, untyped],
    }
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    t = tmp_path / "t.jsonl"
    t.write_text(line, encoding="utf-8")
    cap.capture("s", t, None)
    content, start, end = conn.execute("select content, byte_start, byte_end from raw_capture").fetchone()
    omitted_screenshot = _base64_block("image", "image/png", "[OMITTED:image/png]")
    assert json.loads(content) == {
        "type": "user",
        "message": {
            "content": [
                {"type": "tool_result", "content": [{"type": "text", "text": "Größe"}, omitted_screenshot]},
                _base64_block("document", "application/pdf", "[OMITTED:application/pdf]"),
            ]
        },
        "toolUseResult": [omitted_screenshot, _base64_block("image", None, "[OMITTED:base64]")],
    }
    assert content.endswith("}\n") and "Größe" in content
    assert (start, end) == (0, len(line.encode()))  # the range still covers the original bytes


def test_a_lone_surrogate_in_a_rewritten_line_stays_an_escape(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    line = (
        '{"type":"user","message":{"content":[{"type":"text","text":"cut emoji \\ud83d"},'
        + json.dumps(_base64_block("image", "image/png", "iVBORw0KGgo"))
        + "]}}\n"
    )
    t = tmp_path / "t.jsonl"
    t.write_text(line)
    assert not cap.capture("s", t, None).skipped
    content = conn.execute("select content from raw_capture").fetchone()[0]
    assert "cut emoji \\ud83d" in content and "[OMITTED:image/png]" in content
    assert offset(conn) == len(line)


def test_a_rewritten_line_keeps_its_crlf_ending(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    line = json.dumps({"type": "user", "message": {"content": [_base64_block("image", "image/png", "AAAA")]}})
    t = tmp_path / "t.jsonl"
    t.write_bytes((line + "\r\n").encode())
    cap.capture("s", t, None)
    content = conn.execute("select content from raw_capture").fetchone()[0]
    assert "[OMITTED:image/png]" in content and content.endswith("}\r\n") and content.count("\n") == 1


def test_lines_without_base64_data_are_kept_byte_for_byte(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    conn, cap = setup
    lines = [
        '{"type": "user", "message": {"content": "encode it as base64"}, "meta": {"type": "base64"}}\n',
        '{"type":"assistant","message":{"content":[{"type":"text","text":"Gr\\u00f6\\u00dfe"}]}}\n',
    ]
    t = tmp_path / "t.jsonl"
    t.write_text("".join(lines))
    cap.capture("s", t, None)
    assert conn.execute("select content from raw_capture").fetchone()[0] == "".join(lines)


# ---- work counting ---------------------------------------------------------------------------------


def _entry(kind: str, content: object, **extra: object) -> str:
    return json.dumps({"type": kind, "message": {"content": content}, **extra})


def test_count_work_counts_tool_calls_and_failed_results() -> None:
    from silly_questions.capture.transcript import count_work

    lines = [
        _entry("assistant", [{"type": "text", "text": "x"}, {"type": "tool_use", "id": "1"}, {"type": "tool_use"}]),
        _entry("user", [{"type": "tool_result", "is_error": True}, {"type": "tool_result", "is_error": False}]),
        _entry("user", [{"type": "tool_result"}]),
        _entry("assistant", [{"type": "tool_use", "id": "3"}]),
    ]
    assert count_work("\n".join(lines) + "\n") == (3, 1)


def test_count_work_ignores_sidechains_strings_and_malformed_input() -> None:
    from silly_questions.capture.transcript import count_work

    lines = [
        _entry("assistant", [{"type": "tool_use"}], isSidechain=True),
        _entry("user", [{"type": "tool_result", "is_error": True}], isSidechain=True),
        _entry("assistant", "plain string with tool_use"),
        json.dumps({"type": "assistant", "message": "not a dict"}),
        json.dumps({"type": "assistant", "message": {"content": [1, "x", None]}}),
        json.dumps({"type": "assistant"}),
        json.dumps([1, 2]),
        json.dumps("text"),
        "not json at all",
        "",
        _entry("system", [{"type": "tool_use"}]),
        _entry("assistant", [{"type": "tool_use"}]),
    ]
    assert count_work("\n".join(lines)) == (1, 0)


def test_capture_result_carries_the_work_of_the_stored_block(
    setup: tuple[sqlite3.Connection, TranscriptCapturer], tmp_path: Path
) -> None:
    _, cap = setup
    path = tmp_path / "w.jsonl"
    lines = [
        _entry("assistant", [{"type": "tool_use"}, {"type": "tool_use"}]),
        _entry("user", [{"type": "tool_result", "is_error": True}]),
        json.dumps({"type": "api-request", "message": {"content": [{"type": "tool_use"}]}}),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert cap.capture("w", path, None).work == (2, 1)
    assert cap.capture("w", path, None).work == (0, 0)  # nothing new
    assert cap.capture("w", tmp_path / "missing.jsonl", None).work == (0, 0)
