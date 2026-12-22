"""Incremental, idempotent, fail-closed capture of Claude Code session transcripts."""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from silly_questions.capture.language import detect_language
from silly_questions.capture.redaction import redact
from silly_questions.events.recorder import EventRecorder
from silly_questions.store.types import RawKind, Redaction
from silly_questions.write.service import WriteContext, WriteService


@dataclass(frozen=True)
class CaptureResult:
    new_bytes: int
    capture_ids: tuple[str, ...]
    skipped: bool


class TranscriptCapturer:
    def __init__(self, conn: sqlite3.Connection, *, write: WriteService, events: EventRecorder) -> None:
        self._conn = conn
        self._write = write
        self._events = events

    def capture(self, session_id: str, transcript_path: Path, last_assistant_message: str | None) -> CaptureResult:
        offset = self._offset(session_id)
        block = b""
        try:
            with transcript_path.open("rb") as handle:
                size = handle.seek(0, 2)
                if size < offset:
                    return self._skip(session_id, "transcript shorter than offset")
                handle.seek(offset)
                data = handle.read()
            end = data.rfind(b"\n") + 1  # 0 when there is no complete line yet
            block = data[:end]
        except FileNotFoundError:
            pass
        text = block.decode("utf-8", errors="replace")
        snapshot = last_assistant_message if last_assistant_message and last_assistant_message.strip() else None
        try:
            redacted, redactions = redact(text) if block else ("", [])
            snap = redact(snapshot) if snapshot is not None else None
        except Exception as exc:  # fail closed: any scanner error means nothing is written
            return self._skip(session_id, f"redaction failed: {type(exc).__name__}")
        ctx = WriteContext(
            actor="hook",
            session_id=session_id,
            agent_type=None,
            occasion=f"session:{session_id}",
            justification="automatic raw capture",
        )
        new_offset = offset + len(block)
        ids: list[str] = []
        if block:
            ids.append(self._append(ctx, session_id, "transcript", offset, new_offset, redacted, redactions, True))
        if snap is not None:
            ids.append(self._append(ctx, session_id, "stop_snapshot", new_offset, new_offset, snap[0], snap[1], False))
        return CaptureResult(new_bytes=len(block), capture_ids=tuple(ids), skipped=False)

    def _append(
        self,
        ctx: WriteContext,
        session_id: str,
        kind: RawKind,
        start: int,
        end: int,
        content: str,
        redactions: list[Redaction],
        advance: bool,
    ) -> str:
        return self._write.append_raw_capture(
            ctx,
            session_id=session_id,
            kind=kind,
            byte_start=start,
            byte_end=end,
            content=content,
            language=detect_language(content),
            redactions=redactions,
            advance_offset=advance,
        )

    def _offset(self, session_id: str) -> int:
        row = self._conn.execute(
            "select byte_offset from capture_offset where session_id = ?", (session_id,)
        ).fetchone()
        return int(row[0]) if row else 0

    def _skip(self, session_id: str, reason: str) -> CaptureResult:
        self._events.record("capture_skipped", session_id=session_id, reason=reason)
        return CaptureResult(new_bytes=0, capture_ids=(), skipped=True)
