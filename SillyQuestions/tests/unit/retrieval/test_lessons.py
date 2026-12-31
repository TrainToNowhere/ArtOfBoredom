import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from silly_questions.retrieval.lessons import LessonRecord, lesson_record
from silly_questions.store.db import open_store
from tests.helpers import seed_case, seed_evidence, seed_lesson


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    yield c
    c.close()


@pytest.mark.parametrize(
    ("supports", "contradicts", "base_rate", "expected"),
    [
        (0, 0, 0.5, "untested"),
        (19, 0, 0.5, "open"),  # too few cases, however clear
        (20, 0, 0.5, "confirmed"),
        (0, 19, 0.5, "open"),
        (0, 20, 0.5, "refuted"),
        (12, 8, 0.5, "open"),
        (20, 0, 0.9, "open"),  # not clearly better than without the rule
        (10, 10, 0.9, "refuted"),  # right half of the time, but worse than without the rule
    ],
)
def test_standing(supports: int, contradicts: int, base_rate: float, expected: str) -> None:
    assert LessonRecord(supports, contradicts, 0, base_rate).standing == expected


def reached_confirmed(true_rate: float, cases: int, base_rate: float = 0.5) -> float:
    """Exact probability that a rule is confirmed after any of its first ``cases`` cases, if checked after each."""
    open_: dict[int, float] = {0: 1.0}  # supporting cases -> probability of not having been confirmed before
    confirmed = 0.0
    for n in range(1, cases + 1):
        after: dict[int, float] = {}
        for k, probability in open_.items():
            after[k] = after.get(k, 0.0) + probability * (1 - true_rate)
            after[k + 1] = after.get(k + 1, 0.0) + probability * true_rate
        for k in [k for k in after if LessonRecord(k, n - k, 0, base_rate).standing == "confirmed"]:
            confirmed += after.pop(k)
        open_ = after
    return confirmed


def test_a_rule_without_effect_is_rarely_confirmed_although_it_is_checked_after_every_case() -> None:
    assert reached_confirmed(true_rate=0.5, cases=100) == pytest.approx(0.031, abs=0.001)
    assert reached_confirmed(true_rate=0.7, cases=100) == pytest.approx(0.967, abs=0.001)


@pytest.mark.parametrize(("base_rate", "expected"), [(0.01, 0.079), (0.05, 0.063), (0.1, 0.052), (0.9, 0.005)])
def test_chance_confirms_rare_expectations_more_often(base_rate: float, expected: float) -> None:
    assert reached_confirmed(base_rate, 100, base_rate) == pytest.approx(expected, abs=0.001)


def test_only_checked_evidence_counts(conn: sqlite3.Connection) -> None:
    seed_case(conn, "c0", family_id="f", task="t")
    seed_lesson(conn, "l1", case_id="c0", question_id="q1", base_rate=0.4)
    stances = [("supports", "logic"), ("supports", "human"), ("contradicts", "logic")]
    stances += [("supports", "self"), ("contradicts", "none")]
    for i, (stance, verification) in enumerate(stances, start=1):
        seed_case(conn, f"c{i}", family_id="f", task="t")
        seed_evidence(conn, "l1", f"c{i}", stance=stance, verification=verification)
    assert lesson_record(conn, "l1") == LessonRecord(supports=2, contradicts=1, uncounted=2, base_rate=0.4)


def test_an_unknown_lesson_is_an_error(conn: sqlite3.Connection) -> None:
    with pytest.raises(LookupError):
        lesson_record(conn, "nothing")
