"""Read-only questions to the memory daemon of SillyQuestions."""

import json
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from silly_questions.daemon.client import DaemonError, DaemonUnavailable

from gambler.book import parse
from gambler.forecasts import Reported, beats_fresh_rates

TIMEOUT_S = 10.0
EMBED_BATCH = 32  # texts; the memory answers nobody else meanwhile
Standing = Callable[[str], str | None]
CATEGORY = "gambler"  # SillyQuestions counts cases with it separately
_CHECKED = frozenset({"logic", "human"})  # the memory counts nothing else


class LessonUnreadable(DaemonUnavailable):  # type: ignore[misc]  # silly_questions has no type information
    """The daemon works, but it has a problem with this lesson."""


class Client(Protocol):
    def call(self, op: str, args: Mapping[str, Any]) -> Any: ...


def available(client: Client) -> bool:
    try:
        client.call("health", {})
    except DaemonUnavailable, DaemonError:
        return False
    return True


def embed_in(client: Client) -> Callable[[Sequence[str]], tuple[str, list[list[float]]]]:
    """The language model of the memory, which compares texts by their meaning."""

    def embed(texts: Sequence[str]) -> tuple[str, list[list[float]]]:
        model, vectors = "", []
        for start in range(0, max(len(texts), 1), EMBED_BATCH):
            try:
                answer = client.call("embed", {"texts": list(texts[start : start + EMBED_BATCH])})
            except DaemonError as exc:
                raise DaemonUnavailable(str(exc)) from exc
            model = str(answer["model"])
            vectors += answer["vectors"]
        return model, vectors

    return embed


def reported_in(client: Client) -> Reported:
    """Which situations the memory already has as checked evidence of a lesson."""

    def reported(lesson_id: str) -> set[datetime] | None:
        try:
            lesson = _lesson(client, lesson_id)
        except LessonUnreadable:
            lesson = None  # passed over now; its evidence stays in the book for a later run
        if lesson is None:
            return None
        return {
            parse(case["began_at"]).replace(microsecond=0)
            for case in lesson["evidence_cases"]
            if case["verification"] in _CHECKED
        }

    return reported


def standing_in(client: Client) -> Standing:
    """What the cases say about a lesson: untested, open, confirmed or refuted; None: no such lesson."""

    def standing(lesson_id: str) -> str | None:
        lesson = _lesson(client, lesson_id) or {}
        return None if lesson.get("standing") is None else str(lesson["standing"])

    return standing


def strict(conn: sqlite3.Connection, standing: Standing) -> Standing:
    """The same, but a rule that does not beat the base rates of the days of its tests is still ``open``."""

    def checked(lesson_id: str) -> str | None:
        state = standing(lesson_id)
        return "open" if state == "confirmed" and not beats_fresh_rates(conn, lesson_id) else state

    return checked


def _lesson(client: Client, lesson_id: str) -> Mapping[str, Any] | None:
    """None: there is no such lesson, or another version replaced it. Any other error says nothing about the lesson."""
    try:
        lesson: Mapping[str, Any] = client.call("get", {"id": lesson_id})
    except DaemonError as exc:
        if exc.code != "invalid":
            raise LessonUnreadable(str(exc)) from exc
        return None
    return lesson if lesson.get("status") == "active" else None


def unmarked_cases(memory_db: Path, sessions: Sequence[str]) -> list[str]:
    """Cases reported in these sessions that lack ``CATEGORY``: the category is written by a language model."""
    if not memory_db.exists():
        return []
    with closing(sqlite3.connect(f"{memory_db.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "select distinct c.id from task_case c join protocol p on p.target_id = c.id and p.operation = 'create' "
            "where p.session_id in (select value from json_each(?)) and not exists (select 1 from item_category i "
            "join category k on k.id = i.category_id where i.item_id = c.id and lower(k.name) = ?) order by c.id",
            (json.dumps(sessions), CATEGORY),
        ).fetchall()
    return [row[0] for row in rows]
