"""Statistics derived on demand from events (indexed SQL aggregates, always recomputable)."""

import math
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from silly_questions.events.recorder import format_timestamp
from silly_questions.store.types import RunKind

_UNKNOWN = "unknown"


def wilson_lower_bound(successes: int, trials: int, z: float = 1.96) -> float:
    """Lower bound of the Wilson score interval; 0.0 without trials."""
    if trials == 0:
        return 0.0
    p = successes / trials
    z2 = z * z
    centre = p + z2 / (2 * trials)
    margin = z * math.sqrt((p * (1 - p) + z2 / (4 * trials)) / trials)
    return (centre - margin) / (1 + z2 / trials)


@dataclass(frozen=True)
class ItemStats:
    retrieved: int
    exposures: int
    returned: int
    used: int
    helped: Mapping[str, int]
    harmed: Mapping[str, int]
    confirmed: Mapping[str, int]
    refuted: Mapping[str, int]
    last_used_at: datetime | None
    last_confirmed_at: datetime | None


@dataclass(frozen=True)
class QuestionStats:
    asked_total: int
    asked_30d: int
    distinct_phrasings: int
    mapping_corrections: int


@dataclass(frozen=True)
class RepetitionRate:
    """``cases`` recorded; ``tasks``: chains of a case and its follow-ups; ``rate``: recurring tasks ÷ tasks."""

    cases: int
    tasks: int
    recurring_tasks: int
    rate: float


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


class Statistics:
    def __init__(self, conn: sqlite3.Connection, *, clock: Callable[[], datetime]) -> None:
        self._conn = conn
        self._clock = clock

    def item_stats(self, item_id: str, *, run_kind: RunKind = "real", window_days: int | None = None) -> ItemStats:
        """Aggregate the events of one item, optionally only those within the last ``window_days``."""
        since = format_timestamp(self._clock() - timedelta(days=window_days)) if window_days is not None else None
        rows = self._conn.execute(
            "select type, json_extract(payload_json, '$.verification'), json_extract(payload_json, '$.helped'), "
            "count(*), max(at) from event "
            "where item_id = ? and run_kind = ? and (? is null or at >= ?) "
            "group by type, json_extract(payload_json, '$.verification'), json_extract(payload_json, '$.helped')",
            (item_id, run_kind, since, since),
        ).fetchall()
        counts: dict[str, int] = {}
        helped: dict[str, int] = {}
        harmed: dict[str, int] = {}
        confirmed: dict[str, int] = {}
        refuted: dict[str, int] = {}
        last_used: str | None = None
        last_confirmed: str | None = None
        for type_, verification, verdict, n, latest in rows:
            counts[type_] = counts.get(type_, 0) + n
            key = verification if verification is not None else _UNKNOWN
            if type_ == "feedback":
                if verdict == "yes":
                    helped[key] = helped.get(key, 0) + n
                elif verdict == "no":
                    harmed[key] = harmed.get(key, 0) + n
            elif type_ == "confirmed":
                confirmed[key] = confirmed.get(key, 0) + n
                last_confirmed = max(last_confirmed or latest, latest)
            elif type_ == "refuted":
                refuted[key] = refuted.get(key, 0) + n
            elif type_ == "used":
                last_used = max(last_used or latest, latest)
        return ItemStats(
            retrieved=counts.get("candidate", 0),
            exposures=counts.get("shown_in_hint", 0) + counts.get("returned", 0),
            returned=counts.get("returned", 0),
            used=counts.get("used", 0),
            helped=helped,
            harmed=harmed,
            confirmed=confirmed,
            refuted=refuted,
            last_used_at=_parse(last_used),
            last_confirmed_at=_parse(last_confirmed),
        )

    def question_stats(self, question_id: str, *, run_kind: RunKind = "real") -> QuestionStats:
        """Question statistics; questions merged into this one (one level only) count for it."""
        since = format_timestamp(self._clock() - timedelta(days=30))
        scope = "question_id = ? or question_id in (select id from question where merged_into = ?)"
        asked = self._conn.execute(
            "select count(*), coalesce(sum(at >= ?), 0) from event "  # noqa: S608 - `scope` is an internal literal
            f"where type = 'question_asked' and run_kind = ? and ({scope})",
            (since, run_kind, question_id, question_id),
        ).fetchone()
        corrections = self._conn.execute(
            f"select count(*) from event where type = 'mapping_corrected' and run_kind = ? and ({scope})",  # noqa: S608 - `scope` is an internal literal
            (run_kind, question_id, question_id),
        ).fetchone()[0]
        phrasings = self._conn.execute(
            f"select count(*) from alias where {scope}",  # noqa: S608 - `scope` is an internal literal
            (question_id, question_id),
        ).fetchone()[0]
        return QuestionStats(
            asked_total=asked[0],
            asked_30d=asked[1],
            distinct_phrasings=phrasings,
            mapping_corrections=corrections,
        )

    def repetition_rate(self, *, run_kind: RunKind = "real") -> RepetitionRate:
        """Share of tasks of one run kind that recur: a task is a case with its follow-ups (``follows`` chains), and it
        recurs when one of its cases shares a family with a case of another task. A task split into several reports
        is thus counted once, and its steps never make it recur by themselves."""
        row = self._conn.execute(
            "with recursive chain(id, task) as ("
            " select id, id from task_case where run_kind = :rk and follows is null"
            " union select c.id, chain.task from task_case c join chain on c.follows = chain.id"
            " where c.run_kind = :rk"
            "), member(task, family_id) as ("
            " select chain.task, c.family_id from chain join task_case c on c.id = chain.id"
            ") select (select count(*) from chain), (select count(distinct task) from member),"
            " (select count(distinct m.task) from member m where exists ("
            "  select 1 from member o where o.family_id = m.family_id and o.task <> m.task))",
            {"rk": run_kind},
        ).fetchone()
        cases, tasks, recurring = row
        return RepetitionRate(
            cases=cases, tasks=tasks, recurring_tasks=recurring, rate=recurring / tasks if tasks else 0.0
        )
