"""The standing of a lesson: calculated from the cases that support or contradict it, never stored.

The standing is recalculated after every case, which gives chance many opportunities. ``Z`` is therefore stricter than
the usual 1.96: a rule without effect (base rate 0.5) is confirmed at any time within 100 cases with a probability of
about 3 % instead of 12 %. This holds for independent cases only. For rarer expectations the bound is less exact: the
probability is about 5 % with a base rate of 0.1 and 8 % with 0.01.
"""

import sqlite3
from dataclasses import dataclass

from silly_questions.events.statistics import wilson_lower_bound, wilson_upper_bound
from silly_questions.store.types import Standing

MIN_CASES = 20
Z = 2.58

_RECORD = """
select l.base_rate,
    coalesce(sum(e.verification in ('logic', 'human') and e.stance = 'supports'), 0),
    coalesce(sum(e.verification in ('logic', 'human') and e.stance = 'contradicts'), 0),
    coalesce(sum(e.verification not in ('logic', 'human')), 0)
from lesson l left join lesson_evidence e on e.lesson_id = l.id where l.id = ? group by l.id
"""
_PREVIOUS = """
with recursive previous(id, distance) as (
    select supersedes, 1 from lesson where id = ?
    union all select l.supersedes, p.distance + 1 from previous p join lesson l on l.id = p.id
)
select l.id, l.condition, l.content from previous p join lesson l on l.id = p.id order by p.distance
"""


@dataclass(frozen=True)
class LessonRecord:
    """The evidence of one version of a lesson; ``uncounted`` is evidence without a check."""

    supports: int
    contradicts: int
    uncounted: int
    base_rate: float  # how often the expectation comes true without the rule

    @property
    def cases(self) -> int:
        return self.supports + self.contradicts

    @property
    def standing(self) -> Standing:
        if self.cases == 0:
            return "untested"
        if self.cases >= MIN_CASES:
            if wilson_lower_bound(self.supports, self.cases, Z) > self.base_rate:
                return "confirmed"
            if wilson_upper_bound(self.supports, self.cases, Z) < self.base_rate:
                return "refuted"
        return "open"

    @property
    def summary(self) -> str:
        """The standing with the cases it rests on."""
        return f"{self.standing}, {self.supports} of {self.cases} support" if self.cases else self.standing


@dataclass(frozen=True)
class LessonVersion:
    """A replaced version of a lesson; its evidence stays with it."""

    id: str
    condition: str
    content: str
    record: LessonRecord


def lesson_record(conn: sqlite3.Connection, lesson_id: str) -> LessonRecord:
    row = conn.execute(_RECORD, (lesson_id,)).fetchone()
    if row is None:
        raise LookupError(f"unknown lesson: {lesson_id!r}")
    base_rate, supports, contradicts, uncounted = row
    return LessonRecord(supports, contradicts, uncounted, base_rate)


def previous_versions(conn: sqlite3.Connection, lesson_id: str) -> list[LessonVersion]:
    """The versions that the lesson replaced, latest first."""
    rows = conn.execute(_PREVIOUS, (lesson_id,)).fetchall()
    return [LessonVersion(id_, condition, content, lesson_record(conn, id_)) for id_, condition, content in rows]
