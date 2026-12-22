"""Append-only event recorder."""

import json
import sqlite3
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Literal, get_args

from silly_questions.store.types import RunKind, Verification

EventType = Literal[
    "question_asked",
    "candidate",
    "scored",
    "shown_in_hint",
    "hint_silent",
    "hint_followed",
    "passed_to_stage3",
    "returned",
    "used",
    "feedback",
    "confirmed",
    "refuted",
    "capture_skipped",
    "mapping_corrected",
    "report_reminded",
    "post_write_failed",
]
_EVENT_TYPES: frozenset[str] = frozenset(get_args(EventType))
_RUN_KINDS: frozenset[str] = frozenset(get_args(RunKind))
_VERIFICATIONS: frozenset[str] = frozenset(get_args(Verification))
_HELPED_VALUES: frozenset[str] = frozenset({"yes", "no", "neutral"})
_FEEDBACK_KEYS: frozenset[str] = frozenset({"helped", "verification"})

TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def format_timestamp(moment: datetime) -> str:
    """Format an aware datetime as ISO-8601 UTC ending in ``Z``."""
    return moment.astimezone(UTC).strftime(TIMESTAMP_FORMAT)


class EventRecorder:
    """Writes events; one insert per call, joining any outer transaction."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        clock: Callable[[], datetime],
        new_id: Callable[[str], str],
    ) -> None:
        self._conn = conn
        self._clock = clock
        self._new_id = new_id

    def record(
        self,
        type: EventType,  # part of the specified interface
        *,
        session_id: str | None = None,
        item_id: str | None = None,
        question_id: str | None = None,
        rank: int | None = None,
        score: float | None = None,
        reason: str | None = None,
        payload: Mapping[str, Any] | None = None,
        run_kind: RunKind = "real",
    ) -> None:
        """Insert one event. Raises ``ValueError`` (writing nothing) on invalid input."""
        if type not in _EVENT_TYPES:
            raise ValueError(f"unknown event type: {type!r}")
        if run_kind not in _RUN_KINDS:
            raise ValueError(f"unknown run kind: {run_kind!r}")
        data: Mapping[str, Any] = payload if payload is not None else {}
        if type == "feedback":
            _validate_feedback(data)
        self._conn.execute(
            "insert into event(id, at, type, session_id, item_id, question_id, rank, score, reason, "
            "payload_json, run_kind) values (?,?,?,?,?,?,?,?,?,?,?)",
            (
                self._new_id("ev_"),
                format_timestamp(self._clock()),
                type,
                session_id,
                item_id,
                question_id,
                rank,
                score,
                reason,
                json.dumps(data, sort_keys=True),
                run_kind,
            ),
        )


def _validate_feedback(payload: Mapping[str, Any]) -> None:
    if set(payload) != _FEEDBACK_KEYS:
        raise ValueError(f"feedback payload needs exactly the keys {sorted(_FEEDBACK_KEYS)}")
    if payload["helped"] not in _HELPED_VALUES:
        raise ValueError(f"invalid feedback helped value: {payload['helped']!r}")
    if payload["verification"] not in _VERIFICATIONS:
        raise ValueError(f"invalid feedback verification: {payload['verification']!r}")
