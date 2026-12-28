"""Incremental, idempotent, fail-closed capture of Claude Code session transcripts.

Only conversation entries are kept: JSON lines whose ``type`` is in ``CONVERSATION_TYPES`` (tool calls and their
results are part of ``assistant`` and ``user`` entries); lines that are not a JSON object, or have no ``type``, are
kept too (as they are, unless they hold base64 sources, see below).
Claude Code 2.1.355 also writes request dumps (``api-request*``), attachments (prompt snapshots, agent listings,
credential and organisation context) and bookkeeping entries into the transcript (observed: about nine tenths of a
small session's bytes). They duplicate the conversation, crowd out the evidence the memory subagent reads with a
character limit, skew language detection and hold personal context. The capture's byte range still covers them, so
the offset moves past them.
Base64 sources (screenshots, documents) inside kept entries cannot be redacted and made up most of the bytes of a
browser session: their ``data`` is replaced by ``[OMITTED:<media type>]`` (``[OMITTED:base64]`` without a media
type) and only such a line is re-serialized (compact JSON, UTF-8, lone surrogates as ``\\uXXXX`` escapes); every
other kept line stays byte for byte.
"""

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from silly_questions.capture.language import detect_language
from silly_questions.capture.redaction import redact
from silly_questions.events.recorder import EventRecorder
from silly_questions.store.types import RawKind, Redaction
from silly_questions.write.service import WriteContext, WriteService

CONVERSATION_TYPES = frozenset({"user", "assistant", "system", "summary"})


@dataclass(frozen=True)
class CaptureResult:
    new_bytes: int
    capture_ids: tuple[str, ...]
    skipped: bool
    work: tuple[int, int] = (0, 0)  # (tool calls, failed tool results) of the newly stored transcript block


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
        text = _conversation(block.decode("utf-8", errors="replace"))
        snapshot = last_assistant_message if last_assistant_message and last_assistant_message.strip() else None
        try:
            redacted, redactions = redact(text) if text else ("", [])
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
        new_offset = offset + len(block) if text else offset  # a dump-only block is read again next time
        ids: list[str] = []
        if text:
            ids.append(self._append(ctx, session_id, "transcript", offset, new_offset, redacted, redactions, True))
        if snap is not None:
            ids.append(self._append(ctx, session_id, "stop_snapshot", new_offset, new_offset, snap[0], snap[1], False))
        return CaptureResult(
            new_bytes=new_offset - offset, capture_ids=tuple(ids), skipped=False, work=count_work(redacted)
        )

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


def _conversation(text: str) -> str:
    return "".join(_kept(line) for line in text.splitlines(keepends=True))


def _kept(line: str) -> str:
    """The line as stored: empty for a non-conversation entry, re-serialized only if base64 data was omitted."""
    try:
        entry = json.loads(line)
    except ValueError:
        return line
    if isinstance(entry, dict) and "type" in entry and entry["type"] not in CONVERSATION_TYPES:
        return ""
    if not _omit_base64(entry):
        return line
    return compact_json(entry) + line[len(line.rstrip("\r\n")) :]


def compact_json(node: object) -> str:
    dumped = json.dumps(node, ensure_ascii=False, separators=(",", ":"))
    # A lone surrogate (from a "\ud83d" escape) cannot be stored as UTF-8: write it back as the same JSON escape.
    return dumped.encode("utf-8", "backslashreplace").decode("utf-8")


def _omit_base64(node: object) -> bool:
    """Replace the ``data`` of every base64 source (image, document) in place; True if anything was replaced."""
    replaced = False
    if isinstance(node, dict):
        if node.get("type") == "base64" and "data" in node:
            node["data"] = f"[OMITTED:{node.get('media_type', 'base64')}]"
            replaced = True
        for value in node.values():
            replaced = _omit_base64(value) or replaced
    elif isinstance(node, list):
        for value in node:
            replaced = _omit_base64(value) or replaced
    return replaced


def count_work(transcript_text: str) -> tuple[int, int]:
    """Count (tool calls, failed tool results) in JSONL conversation text; subagent (sidechain) entries are ignored.

    Lenient: unparseable lines and unexpected shapes count as nothing, and nothing raises.
    """
    calls = failed = 0
    for line in transcript_text.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("isSidechain") is True:
            continue
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            if entry.get("type") == "assistant" and part.get("type") == "tool_use":
                calls += 1
            elif entry.get("type") == "user" and part.get("type") == "tool_result" and part.get("is_error") is True:
                failed += 1
    return calls, failed
