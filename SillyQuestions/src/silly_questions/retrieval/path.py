"""The solution path of a case: what raised each question, what was tried and what solved it."""

import json
import sqlite3
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

_STEPS = """
select cq.position, cq.question_id, q.template, cq.asked, cq.user_input, cq.parent_question_id
from case_question cq join question q on q.id = cq.question_id where cq.case_id = ? order by cq.position
"""
_ORIGINS = """
select o.position, o.parent_position, q.id, q.template
from case_origin o left join question q on q.id = o.parent_question_id where o.case_id = ? order by o.rowid
"""
_CREATED = """
select a.id, a.question_id from answer a
join protocol p on p.target_id = a.id and p.operation = 'create' and p.occasion = 'case:' || ? order by a.rowid
"""
_ITEM = """
select coalesce(a.status, l.status, 'case'), coalesce(a.context_json, l.applies_to_json, '{}'),
    coalesce(a.content, 'when ' || l.condition || ': ' || l.content, c.task)
from memory_item m left join answer a on a.id = m.id left join lesson l on l.id = m.id
left join task_case c on c.id = m.id where m.id = ?
"""


@dataclass(frozen=True)
class PathSolution:
    """An answer or lesson the case recorded (``new``) or an item known before.

    ``status`` is that of the answer or lesson, ``case`` for a case, or ``quarantined`` (then without context and text).
    """

    id: str
    new: bool
    status: str
    context: Mapping[str, Any]
    text: str


@dataclass(frozen=True)
class PathAttempt:
    statement: str
    outcome: str
    suspected_cause: str | None


@dataclass(frozen=True)
class PathQuestion:
    """A question of the case before."""

    question_id: str
    question: str


@dataclass(frozen=True)
class PathStep:
    """One question, numbered from 1. It was raised by ``user_input``, by the solutions of ``parent_steps``, by those of
    ``parent_questions`` in the case that this one follows, or by several of them together. Cases from before schema
    version 3 may name nothing."""

    step: int
    question_id: str
    question: str
    asked: str | None
    user_input: str | None
    parent_steps: tuple[int, ...]
    parent_questions: tuple[PathQuestion, ...]
    solutions: tuple[PathSolution, ...]
    attempts: tuple[PathAttempt, ...]


@dataclass(frozen=True)
class SolutionPath:
    """``unlinked_*``: what an old case recorded for a question that is not one of its steps, or for none."""

    steps: tuple[PathStep, ...]
    unlinked_solutions: tuple[PathSolution, ...]
    unlinked_attempts: tuple[PathAttempt, ...]


def solution_path(conn: sqlite3.Connection, case_id: str) -> SolutionPath:
    rows = conn.execute(_STEPS, (case_id,)).fetchall()
    first_position: dict[str, int] = {}  # old cases name only questions, each of them once
    for row in rows:
        first_position.setdefault(row[1], row[0])
    created = dict(conn.execute(_CREATED, (case_id,)).fetchall())
    linked = conn.execute(
        "select item_id, position, new from case_solution where case_id = ? order by rowid", (case_id,)
    ).fetchall()
    known = {item_id for item_id, _, _ in linked}
    linked += [
        (item_id, first_position.get(question), 1) for item_id, question in created.items() if item_id not in known
    ]
    solutions: defaultdict[int | None, list[PathSolution]] = defaultdict(list)
    for item_id, position, new in linked:
        solutions[position].append(_solution(conn, item_id, bool(new)))
    attempts: defaultdict[int | None, list[PathAttempt]] = defaultdict(list)
    for position, question_id, *attempt in conn.execute(
        "select position, question_id, statement, outcome, suspected_cause from hypothesis where case_id = ? "
        "order by rowid",
        (case_id,),
    ).fetchall():
        attempts[first_position.get(question_id) if position is None else position].append(PathAttempt(*attempt))
    parent_steps: defaultdict[int, list[int]] = defaultdict(list)
    parent_questions: defaultdict[int, list[PathQuestion]] = defaultdict(list)
    for position, parent_position, question_id, template in conn.execute(_ORIGINS, (case_id,)).fetchall():
        if parent_position is None:
            parent_questions[position].append(PathQuestion(question_id, template))
        else:
            parent_steps[position].append(parent_position + 1)
    steps = []
    for position, question_id, template, asked, user_input, old_parent in rows:
        if old_parent in first_position:
            parent_steps[position].append(first_position[old_parent] + 1)
        steps.append(
            PathStep(
                step=position + 1,
                question_id=question_id,
                question=template,
                asked=asked,
                user_input=user_input,
                parent_steps=tuple(parent_steps[position]),
                parent_questions=tuple(parent_questions[position]),
                solutions=tuple(solutions[position]),
                attempts=tuple(attempts[position]),
            )
        )
    return SolutionPath(tuple(steps), tuple(solutions[None]), tuple(attempts[None]))


def _solution(conn: sqlite3.Connection, item_id: str, new: bool) -> PathSolution:
    row = conn.execute(_ITEM, (item_id,)).fetchone()
    if row is None:  # its source is not trusted: name it, but do not read from the quarantine
        return PathSolution(item_id, new, "quarantined", {}, "")
    return PathSolution(item_id, new, row[0], json.loads(row[1]), row[2])
