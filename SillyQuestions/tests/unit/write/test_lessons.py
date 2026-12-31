import math
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from itertools import count
from typing import Any

import pytest

from silly_questions.retrieval.lessons import lesson_record, previous_versions
from silly_questions.write.service import DecompositionNode, WriteRejected, WriteService
from tests.unit.write.test_service import NOW, case, ctx, question, raw, rows

HOUR = timedelta(hours=1)
FAKE_KEY = "sk-ant-" + "api03-" + "a" * 40
TABLES = ("lesson", "lesson_origin", "lesson_evidence", "memory_item", "protocol", "case_solution")
_IDS = count()


def at(svc: WriteService, moment: datetime) -> WriteService:
    """The same store at another time."""
    return WriteService(svc.conn, clock=lambda: moment, new_id=lambda prefix: f"{prefix}_later{next(_IDS)}")


def record_lesson(svc: WriteService, evidence: tuple[str, ...] = (), **kw: Any) -> str:
    args: dict[str, Any] = dict(
        condition="it rains", content="take an umbrella", context_values={}, base_rate=0.5, verification="self"
    )
    args.update(kw)
    if "question_id" not in args:
        args["question_id"] = question(svc)
    if "derived_from" not in args:
        args["derived_from"] = [case(svc)]
    return svc.record_lesson(ctx(evidence=evidence), **args)


def record_evidence(svc: WriteService, lesson_id: str, **kw: Any) -> None:
    args: dict[str, Any] = dict(stance="supports", began_at=NOW + timedelta(minutes=1), verification="logic")
    args.update(kw)
    if "case_id" not in args:
        args["case_id"] = case(svc)
    evidence = args.pop("evidence", None)
    if evidence is None:
        evidence = (raw(svc),)
    svc.record_lesson_evidence(ctx(evidence=evidence), lesson_id=lesson_id, **args)


def refused(svc: WriteService, write: Callable[[], object], match: str) -> None:
    before = [rows(svc, table) for table in TABLES]
    with pytest.raises(WriteRejected, match=match):
        write()
    assert [rows(svc, table) for table in TABLES] == before


def test_a_lesson_is_stored_with_its_origins_and_protocol(svc: WriteService) -> None:
    q, first, second = question(svc), case(svc), case(svc)
    lesson = record_lesson(svc, question_id=q, derived_from=[first, second, first], context_values={"b": 1})
    assert svc.conn.execute(
        "select kind, question_id, condition, content, applies_to_json, base_rate, verification, version, status, "
        "supersedes from lesson where id = ?",
        (lesson,),
    ).fetchone() == ("rule", q, "it rains", "take an umbrella", '{"b": 1}', 0.5, "self", 1, "active", None)
    assert svc.conn.execute(
        "select case_id from lesson_origin where lesson_id = ? order by rowid", (lesson,)
    ).fetchall() == [
        (first,),
        (second,),
    ]
    assert svc.conn.execute("select operation from protocol where target_id = ?", (lesson,)).fetchall() == [("create",)]


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"condition": " "}, "condition must not be blank"),
        ({"content": ""}, "content must not be blank"),
        ({"base_rate": 0.0}, "base_rate must lie between 0 and 1"),
        ({"base_rate": 1.0}, "base_rate must lie between 0 and 1"),
        ({"base_rate": -0.1}, "base_rate must lie between 0 and 1"),
        ({"base_rate": math.nan}, "base_rate must lie between 0 and 1"),
        ({"verification": "logic"}, "verification of a lesson must be self or human"),
        ({"verification": "none"}, "verification of a lesson must be self or human"),
        ({"verification": "human"}, "requires a raw_capture id"),
        ({"derived_from": []}, "needs at least one case it was derived from"),
        ({"derived_from": ["nothing"]}, "unknown task_case"),
        ({"question_id": "nothing"}, "unknown question"),
        ({"supersedes": "nothing"}, "is not an active lesson of this question"),
        ({"condition": FAKE_KEY}, "secret in field 'condition'"),
        ({"content": FAKE_KEY}, "secret in field 'content'"),
        ({"context_values": {"key": FAKE_KEY}}, "secret in field 'context_values'"),
    ],
)
def test_an_invalid_lesson_is_refused(svc: WriteService, change: dict[str, Any], match: str) -> None:
    args = {"question_id": question(svc), "derived_from": [case(svc)], **change}
    refused(svc, lambda: record_lesson(svc, **args), match)


def test_the_user_can_vouch_for_a_lesson(svc: WriteService) -> None:
    lesson = record_lesson(svc, evidence=(raw(svc),), verification="human")
    assert svc.conn.execute("select verification from lesson where id = ?", (lesson,)).fetchone() == ("human",)
    assert lesson_record(svc.conn, lesson).standing == "untested"


def test_real_and_evaluation_cases_are_never_mixed(svc: WriteService) -> None:
    lesson, evaluation, q = record_lesson(svc), case(svc), question(svc)
    svc.conn.execute("update task_case set run_kind = 'evaluation' where id = ?", (evaluation,))
    refused(svc, lambda: record_lesson(svc, question_id=q, derived_from=[evaluation]), "run kind")
    later = at(svc, NOW + HOUR)
    capture = (raw(later),)
    refused(svc, lambda: record_evidence(later, lesson, case_id=evaluation, evidence=capture), "run kind")


def test_evidence_of_an_evaluation_run_never_tests_a_real_lesson(svc: WriteService) -> None:
    lesson, evaluation = record_lesson(svc), case(svc)
    svc.conn.execute("update task_case set run_kind = 'evaluation' where id = ?", (evaluation,))
    context = ctx(evidence=(raw(at(svc, NOW + HOUR)),), run_kind="evaluation")
    refused(
        svc,
        lambda: at(svc, NOW + HOUR).record_lesson_evidence(
            context,
            lesson_id=lesson,
            case_id=evaluation,
            stance="supports",
            began_at=NOW + timedelta(minutes=1),
            verification="logic",
        ),
        "run kind",
    )


def test_only_a_situation_that_began_after_the_lesson_can_test_it(svc: WriteService) -> None:
    lesson, tested, later = record_lesson(svc), case(svc), at(svc, NOW + 2 * HOUR)
    capture = (raw(later),)

    def record(began_at: datetime) -> None:
        record_evidence(later, lesson, case_id=tested, evidence=capture, began_at=began_at)

    refused(svc, lambda: record(NOW - HOUR), "must be later than the lesson")
    refused(svc, lambda: record(NOW), "must be later than the lesson")
    refused(svc, lambda: record(NOW + 3 * HOUR), "must not be in the future")
    record(NOW + timedelta(seconds=1))
    assert lesson_record(svc.conn, lesson).supports == 1
    operations = "select operation from protocol where target_id = ? order by rowid"
    assert svc.conn.execute(operations, (lesson,)).fetchall() == [("create",), ("change",)]


def test_a_case_tests_a_lesson_once_and_never_the_lesson_it_shaped(svc: WriteService) -> None:
    origin, tested, later = case(svc), case(svc), at(svc, NOW + HOUR)
    lesson, capture = record_lesson(svc, derived_from=[origin]), (raw(later),)
    refused(
        svc,
        lambda: record_evidence(later, lesson, case_id=origin, evidence=capture),
        "shaped the lesson and cannot be evidence for it",
    )
    record_evidence(later, lesson, case_id=tested, evidence=capture)
    refused(
        svc,
        lambda: record_evidence(later, lesson, case_id=tested, evidence=capture, stance="contradicts"),
        "already has evidence of case",
    )


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"stance": "maybe"}, "invalid stance"),
        ({"verification": "sure"}, "invalid verification"),
        ({"evidence": ()}, "requires a raw_capture id"),
        ({"case_id": "nothing"}, "unknown task_case"),
    ],
)
def test_invalid_evidence_is_refused(svc: WriteService, change: dict[str, Any], match: str) -> None:
    lesson = record_lesson(svc)
    args = {"case_id": case(svc), "evidence": (raw(svc),), **change}
    refused(svc, lambda: record_evidence(at(svc, NOW + HOUR), lesson, **args), match)


def test_unchecked_evidence_is_kept_but_does_not_count(svc: WriteService) -> None:
    lesson = record_lesson(svc)
    record_evidence(at(svc, NOW + HOUR), lesson, verification="self", evidence=())
    record = lesson_record(svc.conn, lesson)
    assert (record.supports, record.uncounted, record.standing) == (0, 1, "untested")


def test_a_new_version_starts_without_evidence(svc: WriteService) -> None:
    q, later = question(svc), at(svc, NOW + HOUR)
    old = record_lesson(svc, question_id=q)
    record_evidence(later, old)
    new = record_lesson(svc, question_id=q, supersedes=old, content="take a coat")
    assert lesson_record(svc.conn, old).supports == 1
    assert lesson_record(svc.conn, new).standing == "untested"
    assert svc.conn.execute("select id, version, status from lesson order by version").fetchall() == [
        (old, 1, "invalidated"),
        (new, 2, "active"),
    ]


def test_only_the_active_version_can_be_tested_or_replaced(svc: WriteService) -> None:
    q, other, origin, tested, capture = question(svc), question(svc), [case(svc)], case(svc), (raw(svc),)
    old = record_lesson(svc, question_id=q)
    new = record_lesson(svc, question_id=q, supersedes=old, content="take a coat")
    later = at(svc, NOW + HOUR)
    refused(svc, lambda: record_evidence(later, old, case_id=tested, evidence=capture), "is not an active lesson")
    for question_id, replaced in ((q, old), (other, new)):
        args = {"question_id": question_id, "derived_from": origin, "supersedes": replaced}
        refused(svc, lambda args=args: record_lesson(svc, **args), "is not an active lesson of this question")  # type: ignore[misc]


def test_a_known_lesson_can_solve_a_step(svc: WriteService) -> None:
    lesson = record_lesson(svc)
    solved = case(svc, decomposition=[DecompositionNode(question(svc), None, 0, known_item_ids=[lesson])])
    assert svc.conn.execute("select item_id, new from case_solution where case_id = ?", (solved,)).fetchall() == [
        (lesson, 0)
    ]


def test_a_check_from_before_the_situation_proves_nothing(svc: WriteService) -> None:
    lesson, tested, later = record_lesson(svc), case(svc), at(svc, NOW + HOUR)
    early, late = raw(svc), raw(later, byte_start=5, byte_end=9)
    for verification in ("logic", "human"):
        refused(
            svc,
            lambda verification=verification: record_evidence(  # type: ignore[misc]
                later, lesson, case_id=tested, evidence=(early,), verification=verification
            ),
            "needs a raw_capture from after the situation began",
        )
    record_evidence(later, lesson, case_id=tested, evidence=(early, late))
    assert lesson_record(svc.conn, lesson).supports == 1


def test_the_same_situation_counts_once(svc: WriteService) -> None:
    lesson, later = record_lesson(svc), at(svc, NOW + HOUR)
    other, tested, capture = record_lesson(svc), case(svc), (raw(later),)
    record_evidence(later, lesson, verification="self", evidence=())  # a claim does not block its later check
    record_evidence(later, lesson, evidence=capture)
    refused(
        svc,
        lambda: record_evidence(later, lesson, case_id=tested, evidence=capture, stance="contradicts"),
        "already has checked evidence of the situation that began at 2026-12-22T00:01:00Z",
    )
    record_evidence(later, lesson, verification="self", evidence=())
    record_evidence(later, lesson, evidence=capture, began_at=NOW + timedelta(minutes=2))
    record_evidence(later, other, evidence=capture)  # one situation can test several lessons
    record = lesson_record(svc.conn, lesson)
    assert (record.supports, record.contradicts, record.uncounted) == (2, 0, 2)


def test_began_at_is_compared_as_a_moment_whatever_its_offset(svc: WriteService) -> None:
    lesson, tested, later = record_lesson(svc), case(svc), at(svc, NOW + 2 * HOUR)
    capture, east = (raw(later),), timezone(3 * HOUR)
    before = (NOW - timedelta(minutes=1)).astimezone(east)  # its clock shows a later time than the lesson
    assert before.replace(tzinfo=None) > NOW.replace(tzinfo=None)
    refused(
        svc,
        lambda: record_evidence(later, lesson, case_id=tested, evidence=capture, began_at=before),
        "must be later than the lesson",
    )
    refused(
        svc,
        lambda: record_evidence(later, lesson, case_id=tested, evidence=capture, began_at=datetime(2026, 12, 23)),
        "timezone-aware",
    )
    extreme = datetime(9999, 12, 31, 23, 59, tzinfo=timezone(-3 * HOUR))
    refused(
        svc,
        lambda: record_evidence(later, lesson, case_id=tested, evidence=capture, began_at=extreme),
        "timestamp out of range",
    )
    record_evidence(later, lesson, case_id=tested, evidence=capture, began_at=(NOW + HOUR).astimezone(east))
    assert svc.conn.execute("select began_at from lesson_evidence").fetchall() == [("2026-12-22T01:00:00Z",)]


def test_a_lesson_cannot_be_repeated_to_forget_its_evidence(svc: WriteService) -> None:
    q, origin = question(svc), [case(svc)]
    first = record_lesson(svc, question_id=q, derived_from=origin)
    same = {"question_id": q, "derived_from": origin}
    refused(svc, lambda: record_lesson(svc, **same), f"repeats lesson '{first}'")
    refused(svc, lambda: record_lesson(svc, **same, condition="It  rains."), "repeats lesson")
    refused(svc, lambda: record_lesson(svc, **same, base_rate=0.4), "repeats lesson")  # would split the evidence
    refused(svc, lambda: record_lesson(svc, **same, supersedes=first), "repeats lesson")
    second = record_lesson(svc, **same, base_rate=0.4, supersedes=first)  # a corrected base rate is a new version
    refused(svc, lambda: record_lesson(svc, **same, supersedes=second), f"repeats lesson '{first}'")
    third = record_lesson(svc, **same, base_rate=0.3, supersedes=second)
    record_lesson(svc, **same, context_values={"city": "Rome"})
    record_lesson(svc, **same, content="take a coat")
    record_lesson(svc)  # another question
    assert [version.id for version in previous_versions(svc.conn, third)] == [second, first]
    assert previous_versions(svc.conn, first) == []


def test_a_replaced_lesson_returns_only_with_its_history(svc: WriteService) -> None:
    q, origin = question(svc), [case(svc)]
    same = {"question_id": q, "derived_from": origin}
    first = record_lesson(svc, **same)
    second = record_lesson(svc, **same, content="take a coat", supersedes=first)
    refused(svc, lambda: record_lesson(svc, **same, base_rate=0.51), f"repeats lesson '{first}'")
    third = record_lesson(svc, **same, base_rate=0.51, supersedes=second)
    assert [version.id for version in previous_versions(svc.conn, third)] == [second, first]


def test_opposite_signs_are_different_rules(svc: WriteService) -> None:
    same = {"question_id": question(svc), "derived_from": [case(svc)]}
    for content in ("-2 % the next day", "+2 % the next day", "<2 %", ">2 %", ">2"):
        record_lesson(svc, **same, content=content)
    refused(svc, lambda: record_lesson(svc, **same, content=" >2  %. "), "repeats lesson")
