"""Statistics derived on demand from events (indexed SQL aggregates, always recomputable)."""

import json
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


def wilson_upper_bound(successes: int, trials: int, z: float = 1.96) -> float:
    """Upper bound of the Wilson score interval; 1.0 without trials."""
    return 1.0 - wilson_lower_bound(trials - successes, trials, z)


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
class SubtaskStats:
    """A subtask is a step of a case: a question whose answer had to be found, because the memory did not have it."""

    cases: int  # with at least one subtask
    subtasks: int
    needed_again: int  # an answer or lesson found was used by any later report
    needed_elsewhere: int  # of these: used from another session than the one that found the answer
    answered_before: int  # an earlier step or case had already found an answer to the same question

    @property
    def rate(self) -> float:
        return self.needed_again / self.subtasks if self.subtasks else 0.0


# entry: answers and lessons; found: entries that supersede nothing, with the case and step they solved (cases from
# before schema version 3 have no steps: there the question stands for the step); version: such an entry and the
# entries that later superseded it; found_use: their uses; subtask: one row per case and step.
_SUBTASKS = """
with recursive entry(id, question_id, supersedes) as (
    select id, question_id, supersedes from answer
    union all select id, question_id, supersedes from lesson
), found(entry_id, question_id, session_id, case_id, recorded_at, position, before) as (
    select a.id, a.question_id, p.session_id, c.id, c.recorded_at, coalesce(s.position, 0),
        rank() over (partition by a.question_id order by c.recorded_at, c.id, coalesce(s.position, 0)) > 1
    from entry a
    join protocol p on p.target_id = a.id and p.operation = 'create'
    join task_case c on p.occasion = 'case:' || c.id
    left join case_solution s on s.case_id = c.id and s.item_id = a.id and s.new = 1
    where a.supersedes is null and c.run_kind = :run_kind
), version(found_id, entry_id, session_id) as (
    select entry_id, entry_id, session_id from found
    union select v.found_id, a.id, v.session_id from version v join entry a on a.supersedes = v.entry_id
), found_use(found_id, elsewhere) as (
    select v.found_id, e.session_id is not v.session_id
    from version v join event e on e.item_id = v.entry_id
    where e.type = 'used' and e.run_kind = :run_kind and not (:exclude_uses and exists (
        select 1 from protocol p join item_category i on i.item_id = p.target_id
        where p.session_id = e.session_id and p.operation = 'create'
        and p.target_id in (select id from task_case)
        and i.category_id in (select value from json_each(:categories))))
), subtask(case_id, again, elsewhere, before) as (
    select f.case_id,
        max(f.entry_id in (select found_id from found_use)),
        max(f.entry_id in (select found_id from found_use where elsewhere)),
        max(f.before)
    from found f
    where f.recorded_at >= :since and (:categories is null or :exclude <> exists (
        select 1 from item_category i where i.item_id = f.case_id
        and i.category_id in (select value from json_each(:categories))))
    group by f.case_id, f.position, f.question_id
)
select count(distinct case_id), count(*), coalesce(sum(again), 0), coalesce(sum(elsewhere), 0),
    coalesce(sum(before), 0)
from subtask
"""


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

    def _category_ids(self, name: str) -> list[str]:
        """Categories with this name; not compared in SQL, which ignores the case of ASCII letters only."""
        rows = self._conn.execute("select id, name from category").fetchall()
        return [id_ for id_, other in rows if other.casefold() == name.casefold()]

    def subtasks(
        self,
        *,
        since: datetime,
        run_kind: RunKind = "real",
        category: str | None = None,
        exclude: bool = False,
        exclude_uses: bool = False,
    ) -> SubtaskStats:
        """Subtasks of the cases of one run kind recorded from ``since`` on, and how many of them were needed again.

        Looking up an entry only shows that it was needed again, and an entry that supersedes another one updates it;
        neither is a subtask. ``category`` limits the count to cases with that category, with ``exclude`` to all others;
        with ``exclude_uses``, an entry that only cases of that category used does not count as needed again.
        ``answered_before`` always looks at the earlier cases of every category."""
        params = {
            "run_kind": run_kind,
            "since": format_timestamp(since),
            "categories": None if category is None else json.dumps(self._category_ids(category)),
            "exclude": exclude,
            "exclude_uses": exclude_uses,
        }
        row = self._conn.execute(_SUBTASKS, params).fetchone()
        return SubtaskStats(*row)
