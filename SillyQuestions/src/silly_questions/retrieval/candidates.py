"""Retrieval stage 1: candidate generation (exact alias, full-text and vector search, hard filters).

Scores (``base_score``, always in [0, 1]):

* exact alias hit: 1.0
* vector hit: ``1 - cosine_distance``, clamped to [0, 1]
* full-text hit: ``x / (1 + x)`` with ``x = max(0, -bm25)``. FTS5's ``bm25()`` is negative for matches (more
  negative = better), so the mapping is monotone, 0 for no evidence and approaches but never reaches 1.

An item found several ways keeps its highest score (and that origin; on equal scores the first found wins, with
the order alias, full-text, vector). Each source is asked for ``limit * 3`` rows (at most 4096, the sqlite-vec
limit) because expansion of questions to answers, filtering and deduplication drop rows; fewer than ``limit``
candidates may therefore be returned even if more exist. Answers inherit the categories of their question (their
own plus the question's, sorted), lessons have only those. Answers not yet valid (``valid_from > now``) or no longer
valid (``valid_to < now``) and replaced lessons are dropped. One question adds at most ten
lessons, so that they leave room for other candidates. The quarantine schema ``q`` is never queried.
"""

import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from silly_questions.retrieval.lessons import LessonRecord, lesson_record
from silly_questions.retrieval.models import Embedder
from silly_questions.store.db import VecTable, vec_knn
from silly_questions.store.text import normalize_phrasing
from silly_questions.store.types import Standing, Trust, Verification

Kind = Literal["question", "answer", "case", "lesson"]
Origin = Literal["alias", "fts", "vector"]

_OVERSAMPLE = 3
# A question can collect many lessons, and they all get its score: without a limit they would fill the candidates.
_LESSONS_BY_MATCH = 5  # of one question, those that fit the query best themselves
_LESSONS_BY_STANDING = 5  # and of its other lessons those with the best standing
_STANDING_ORDER: tuple[Standing, ...] = ("confirmed", "open", "untested", "refuted")
_MAX_K = 4096
_WORD = re.compile(r"[^\W_]+")
# (table, hit handler name) pairs; table names are fixed constants, never user input.
_FTS_SOURCES = (
    ("fts_question", "_question_hit"),
    ("fts_alias", "_alias_hit"),
    ("fts_answer", "_answer_hit"),
    ("fts_case", "_case_hit"),
    ("fts_lesson", "_lesson_hit"),
)
_VEC_SOURCES: tuple[tuple[VecTable, str], ...] = (
    ("vec_question", "_question_hit"),
    ("vec_alias", "_alias_hit"),
    ("vec_case", "_case_hit"),
    ("vec_lesson", "_lesson_hit"),
)
_ANSWER_SELECT = (
    "select a.id, a.question_id, a.content, a.context_json, a.verification, a.recorded_at, s.trust "
    "from answer a left join source s on s.id = a.source_id "
    "where a.status = 'active' and (a.valid_from is null or a.valid_from <= ?) "
    "and (a.valid_to is null or a.valid_to >= ?) "
)
_ANSWERS_OF_QUESTION = _ANSWER_SELECT + "and a.question_id = ? order by a.recorded_at, a.id"
_ANSWER_BY_ID = _ANSWER_SELECT + "and a.id = ?"
_LESSON_SELECT = (
    "select id, question_id, condition, applies_to_json, verification, recorded_at, content "
    "from lesson where status = 'active' "
)
_LESSONS_OF_QUESTION = _LESSON_SELECT + "and question_id = ? order by recorded_at, id"
_LESSON_BY_ID = _LESSON_SELECT + "and id = ?"
_QUESTION_CATEGORIES = (
    "select c.name from question_category qc join category c on c.id = qc.category_id "
    "where qc.question_id = ? order by c.name"
)
_ITEM_CATEGORIES = (
    "select c.name from item_category ic join category c on c.id = ic.category_id where ic.item_id = ? order by c.name"
)


@dataclass(frozen=True)
class Candidate:
    kind: Kind
    item_id: str | None
    question_id: str | None
    title: str
    text: str
    origin: Origin
    base_score: float
    verification: Verification | None
    trust: Trust | None
    categories: tuple[str, ...]
    volatile: bool
    created_at: datetime
    record: LessonRecord | None = None  # of a lesson


@dataclass(frozen=True)
class _Hit:
    score: float
    origin: Origin


@dataclass(frozen=True)
class _Question:
    id: str
    template: str
    volatile: bool
    created_at: str


_Hits = dict[str, _Hit]


def _keep(hits: _Hits, key: str, score: float, origin: Origin) -> None:
    current = hits.get(key)
    if current is None or score > current.score:
        hits[key] = _Hit(score, origin)


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fts_query(text: str) -> str:
    """Quote every word as an FTS5 string and join with OR; never passes raw user text to MATCH."""
    words = dict.fromkeys(_WORD.findall(text))
    return " OR ".join(f'"{word}"' for word in words)


def _fts_score(bm25: float) -> float:
    evidence = max(0.0, -bm25)
    return evidence / (1.0 + evidence)


def _vec_score(distance: float) -> float:
    return min(1.0, max(0.0, 1.0 - distance))


def _context_matches(answer_context_json: str, context: Mapping[str, Any]) -> bool:
    answer_context = json.loads(answer_context_json)
    return all(context[key] == value for key, value in answer_context.items() if key in context)


class _Search:
    """One ``find_candidates`` call: collects hits, then expands and filters them into candidates."""

    def __init__(self, conn: sqlite3.Connection, context: Mapping[str, Any], now: datetime) -> None:
        self._conn = conn
        self._context: Mapping[str, Any] = json.loads(json.dumps(context, default=str))
        self._now = _iso(now)
        self._questions: dict[str, _Question | None] = {}
        self.question_hits: _Hits = {}
        self.answer_hits: _Hits = {}
        self.case_hits: _Hits = {}
        self.lesson_hits: _Hits = {}

    # ---- hit collection --------------------------------------------------------------------------

    def collect(self, query: str, embedder: Embedder, n: int) -> None:
        for (question_id,) in self._conn.execute(
            "select distinct question_id from alias where phrasing = ? order by question_id",
            (normalize_phrasing(query),),
        ).fetchall():
            self._question_hit(question_id, 1.0, "alias")
        fts = _fts_query(query)
        if fts:
            for table, handler in _FTS_SOURCES:
                rows = self._conn.execute(
                    f"select id, bm25({table}) from {table} where {table} match ? order by bm25({table}), id limit ?",  # noqa: S608
                    (fts, n),
                ).fetchall()
                hit: Callable[[str, float, Origin], None] = getattr(self, handler)
                for row_id, bm25 in rows:
                    hit(row_id, _fts_score(bm25), "fts")
        [vector] = embedder.embed([query])
        for table, handler in _VEC_SOURCES:
            hit = getattr(self, handler)
            for key, distance in vec_knn(self._conn, table, vector, n):
                hit(key, _vec_score(distance), "vector")

    def _resolve_question(self, question_id: str) -> _Question | None:
        """Follow ``merged_into`` to the surviving question; ``None`` for unknown ids, dangling links and cycles."""
        if question_id in self._questions:
            return self._questions[question_id]
        seen: set[str] = set()
        current: str | None = question_id
        result: _Question | None = None
        while current is not None and current not in seen:
            seen.add(current)
            row = self._conn.execute(
                "select id, template, volatile, created_at, status, merged_into from question where id = ?",
                (current,),
            ).fetchone()
            if row is None:
                break
            if row[4] != "merged":
                result = _Question(row[0], row[1], bool(row[2]), row[3])
                break
            current = row[5]
        self._questions[question_id] = result
        return result

    def _question_hit(self, question_id: str, score: float, origin: Origin) -> None:
        question = self._resolve_question(question_id)
        if question is not None:
            _keep(self.question_hits, question.id, score, origin)

    def _alias_hit(self, alias_id: str, score: float, origin: Origin) -> None:
        row = self._conn.execute("select question_id from alias where id = ?", (alias_id,)).fetchone()
        if row is not None:
            self._question_hit(row[0], score, origin)

    def _answer_hit(self, answer_id: str, score: float, origin: Origin) -> None:
        _keep(self.answer_hits, answer_id, score, origin)

    def _case_hit(self, case_id: str, score: float, origin: Origin) -> None:
        _keep(self.case_hits, case_id, score, origin)

    def _lesson_hit(self, lesson_id: str, score: float, origin: Origin) -> None:
        _keep(self.lesson_hits, lesson_id, score, origin)

    # ---- expansion into candidates ---------------------------------------------------------------

    def candidates(self) -> list[Candidate]:
        found: list[Candidate] = []
        answers: dict[str, Candidate] = {}
        lessons: dict[str, Candidate] = {}
        for question_id, hit in self.question_hits.items():
            usable_answers = self._answers(_ANSWERS_OF_QUESTION, question_id, hit)
            usable_lessons = self._lessons(_LESSONS_OF_QUESTION, question_id, hit)
            if not usable_answers and not usable_lessons:
                found.append(self._question_candidate(question_id, hit))
            for candidate in usable_answers:
                _merge_solution(answers, candidate)
            for candidate in usable_lessons:
                _merge_solution(lessons, candidate)
        for answer_id, hit in self.answer_hits.items():
            for candidate in self._answers(_ANSWER_BY_ID, answer_id, hit):
                _merge_solution(answers, candidate)
        for lesson_id, hit in self.lesson_hits.items():
            for candidate in self._lessons(_LESSON_BY_ID, lesson_id, hit):
                _merge_solution(lessons, candidate)
        found.extend(answers.values())
        found.extend(self._limited(lessons.values()))
        found.extend(c for c in (self._case_candidate(i, h) for i, h in self.case_hits.items()) if c is not None)
        return found

    def _limited(self, lessons: Iterable[Candidate]) -> Iterator[Candidate]:
        """At most ``_LESSONS_BY_MATCH + _LESSONS_BY_STANDING`` lessons of each question."""

        def own_match(candidate: Candidate) -> tuple[float, str]:
            hit = self.lesson_hits.get(candidate.item_id or "")
            return (-hit.score if hit else 0.0, candidate.item_id or "")

        def standing(candidate: Candidate) -> int:
            assert candidate.record is not None  # noqa: S101 - lessons always carry their record
            return _STANDING_ORDER.index(candidate.record.standing)

        of_question: dict[str | None, list[Candidate]] = {}
        for candidate in lessons:
            of_question.setdefault(candidate.question_id, []).append(candidate)
        for group in of_question.values():
            group.sort(key=own_match)
            yield from group[:_LESSONS_BY_MATCH]
            yield from sorted(group[_LESSONS_BY_MATCH:], key=standing)[:_LESSONS_BY_STANDING]

    def _answers(self, sql: str, param: str, hit: _Hit) -> list[Candidate]:
        """Active, unexpired, context-compatible answers of ``sql`` as candidates."""
        rows = self._conn.execute(sql, (self._now, self._now, param)).fetchall()
        candidates = (self._answer_candidate(row, hit) for row in rows if _context_matches(row[3], self._context))
        return [c for c in candidates if c is not None]

    def _answer_candidate(self, row: tuple[Any, ...], hit: _Hit) -> Candidate | None:
        question = self._resolve_question(row[1])
        if question is None:
            return None
        return Candidate(
            kind="answer",
            item_id=row[0],
            question_id=question.id,
            title=question.template,
            text=row[2],
            origin=hit.origin,
            base_score=hit.score,
            verification=row[4],
            trust=row[6],
            categories=tuple(
                sorted(
                    set(self._categories(_ITEM_CATEGORIES, row[0]))
                    | set(self._categories(_QUESTION_CATEGORIES, question.id))
                )
            ),
            volatile=question.volatile,
            created_at=datetime.fromisoformat(row[5]),
        )

    def _question_candidate(self, question_id: str, hit: _Hit) -> Candidate:
        question = self._resolve_question(question_id)
        assert question is not None  # noqa: S101 - question hits are stored resolved
        return Candidate(
            kind="question",
            item_id=None,
            question_id=question.id,
            title=question.template,
            text="",
            origin=hit.origin,
            base_score=hit.score,
            verification=None,
            trust=None,
            categories=self._categories(_QUESTION_CATEGORIES, question.id),
            volatile=question.volatile,
            created_at=datetime.fromisoformat(question.created_at),
        )

    def _case_candidate(self, case_id: str, hit: _Hit) -> Candidate | None:
        row = self._conn.execute(
            "select task, outcome, verification, success_criterion, recorded_at from task_case where id = ?",
            (case_id,),
        ).fetchone()
        if row is None:
            return None
        summary = f"outcome: {row[1]}; verification: {row[2]}"
        if row[3]:
            summary += f"; success criterion: {row[3]}"
        return Candidate(
            kind="case",
            item_id=case_id,
            question_id=None,
            title=row[0],
            text=summary,
            origin=hit.origin,
            base_score=hit.score,
            verification=row[2],
            trust=None,
            categories=self._categories(_ITEM_CATEGORIES, case_id),
            volatile=False,
            created_at=datetime.fromisoformat(row[4]),
        )

    def _lessons(self, sql: str, param: str, hit: _Hit) -> list[Candidate]:
        """Active, context-compatible lessons of ``sql`` as candidates."""
        rows = self._conn.execute(sql, (param,)).fetchall()
        candidates = (self._lesson_candidate(row, hit) for row in rows if _context_matches(row[3], self._context))
        return [c for c in candidates if c is not None]

    def _lesson_candidate(self, row: tuple[Any, ...], hit: _Hit) -> Candidate | None:
        question = self._resolve_question(row[1])
        if question is None:
            return None
        record = lesson_record(self._conn, row[0])
        return Candidate(
            kind="lesson",
            item_id=row[0],
            question_id=question.id,
            title=row[2],
            text=f"{row[6]}; standing: {record.summary}, base rate {record.base_rate:g}",
            origin=hit.origin,
            base_score=hit.score,
            verification=row[4],
            trust=None,
            categories=self._categories(_QUESTION_CATEGORIES, question.id),
            volatile=question.volatile,
            created_at=datetime.fromisoformat(row[5]),
            record=record,
        )

    def _categories(self, sql: str, item_id: str) -> tuple[str, ...]:
        return tuple(name for (name,) in self._conn.execute(sql, (item_id,)).fetchall())


def _merge_solution(solutions: dict[str, Candidate], candidate: Candidate) -> None:
    assert candidate.item_id is not None  # noqa: S101 - answers and lessons always carry an id
    current = solutions.get(candidate.item_id)
    if current is None or candidate.base_score > current.base_score:
        solutions[candidate.item_id] = candidate


def _sort_key(candidate: Candidate) -> tuple[bool, float, str, str, str]:
    return (
        candidate.origin != "alias",
        -candidate.base_score,
        candidate.kind,
        candidate.item_id or "",
        candidate.question_id or "",
    )


def find_candidates(
    conn: sqlite3.Connection,
    embedder: Embedder,
    query: str,
    context: Mapping[str, Any],
    *,
    limit: int,
    now: datetime,
) -> list[Candidate]:
    """Stage-1 candidates for ``query``: alias hits first, then by ``base_score``; deterministic, at most ``limit``."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    search = _Search(conn, context, now)
    search.collect(query, embedder, min(limit * _OVERSAMPLE, _MAX_K))
    return sorted(search.candidates(), key=_sort_key)[:limit]


def find_family(conn: sqlite3.Connection, embedder: Embedder, case_id: str, *, threshold: float) -> str | None:
    """Family of the most similar other case of the same ``run_kind`` with cosine similarity >= ``threshold``."""
    row = conn.execute("select task, run_kind from task_case where id = ?", (case_id,)).fetchone()
    if row is None:
        raise LookupError(f"unknown case: {case_id!r}")
    task, run_kind = row
    [vector] = embedder.embed([task])
    total = int(conn.execute("select count(*) from task_case").fetchone()[0])
    # Ask for every case (capped at the sqlite-vec limit) so the run_kind filter cannot starve the result.
    neighbours = sorted(vec_knn(conn, "vec_case", vector, min(max(total, 1), _MAX_K)), key=lambda kv: (kv[1], kv[0]))
    for other_id, distance in neighbours:
        if other_id == case_id or 1.0 - distance < threshold:
            continue
        other = conn.execute("select family_id, run_kind from task_case where id = ?", (other_id,)).fetchone()
        if other is not None and other[1] == run_kind:
            return str(other[0])
    return None
