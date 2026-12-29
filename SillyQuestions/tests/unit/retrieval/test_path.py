import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from silly_questions.retrieval.path import PathAttempt, solution_path
from silly_questions.store.db import open_store
from tests.helpers import seed_case, seed_entry, seed_step

# Paths of new cases are tested with the reports that write them (tests/unit/write/test_report.py).


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    yield c
    c.close()


def test_an_old_case_shows_what_it_recorded_for_its_questions(conn: sqlite3.Connection) -> None:
    seed_case(conn, "c0", family_id="f0", task="earlier")
    seed_entry(conn, "a0", case_id="c0", question_id="q2")
    seed_case(conn, "c1", family_id="f1", task="t")
    for answer, question in (("a1", "q1"), ("a2", "q1"), ("a3", "q3")):
        seed_entry(conn, answer, case_id="c1", question_id=question)
    seed_step(conn, "c1", "q1", 0)
    seed_step(conn, "c1", "q2", 1, parent="q1")
    insert = "insert into hypothesis(id, case_id, question_id, statement, outcome, recorded_at) values (?,?,?,?,?,?)"
    for hypothesis, question_id in (("h1", "q2"), ("h2", "q3"), ("h3", None)):
        conn.execute(insert, (hypothesis, "c1", question_id, hypothesis, "open", "2026-12-01"))
    path = solution_path(conn, "c1")
    first, second = path.steps
    assert (first.step, first.question, first.asked, first.user_input) == (1, "Question q1?", None, None)
    assert [(s.id, s.new, s.status, s.text) for s in first.solutions] == [
        ("a1", True, "active", "found"),
        ("a2", True, "active", "found"),
    ]
    assert (second.parent_steps, second.parent_questions) == ((1,), ())
    assert second.solutions == ()  # the answer of another case is not claimed as the solution
    assert second.attempts == (PathAttempt("h1", "open", None),)
    assert [s.id for s in path.unlinked_solutions] == ["a3"]
    assert [a.statement for a in path.unlinked_attempts] == ["h2", "h3"]
