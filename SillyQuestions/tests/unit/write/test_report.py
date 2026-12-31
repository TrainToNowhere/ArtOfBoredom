from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

from silly_questions.retrieval.path import PathQuestion, solution_path
from silly_questions.write.report import (
    Report,
    ReportAlias,
    ReportAnswer,
    ReportCase,
    ReportCaseQuestion,
    ReportHypothesis,
    ReportLesson,
    ReportLessonEvidence,
    ReportQuestion,
    ReportSource,
    record_report,
)
from silly_questions.write.service import WriteIdentity, WriteRejected, WriteService
from tests.unit.write.test_service import NOW, raw, rows, source

IDENTITY = WriteIdentity(actor="memory", session_id="s", agent_type="memory", run_kind="evaluation")
QUESTION = ReportQuestion(
    ref="new:q1",
    template="What is {x}?",
    params_schema={},
    categories=["c"],
    volatile=False,
    why_no_existing="none fits",
    justification="why question",
)
SOURCE = ReportSource(
    ref="new:s1", kind="own_execution", location="session:s", trust="high", justification="why source"
)
ALIAS = ReportAlias(phrasing="x?", question="new:q1", confidence=0.9, justification="why alias")
STEP = ReportCaseQuestion(1, "new:q1", "What is x?", user_input="Was ist x?")
CASE = ReportCase(
    task="t",
    language="de",
    questions=[STEP],
    success_criterion="c",
    criterion_set_at=None,
    verifiability="logic",
    outcome="success",
    verification="self",
    raw_capture_ids=[],
    categories=[],
    follows=None,
    justification="why case",
)
ANSWER = ReportAnswer(
    step=1,
    source="new:s1",
    context_values={},
    content="x is 1",
    verification="self",
    raw_capture_ids=[],
    valid_from=None,
    valid_to=None,
    supersedes=None,
    justification="why answer",
)
HYPOTHESIS = ReportHypothesis(
    statement="x is 2",
    context_values={},
    outcome="refuted",
    suspected_cause="off by one",
    step=1,
    raw_capture_ids=[],
    justification="why hypothesis",
)
LESSON = ReportLesson(
    step=1,
    condition="it rains",
    content="take an umbrella",
    context_values={},
    base_rate=0.5,
    derived_from=[],
    verification="self",
    raw_capture_ids=[],
    supersedes=None,
    justification="why lesson",
)
EVIDENCE = ReportLessonEvidence(
    lesson="l_unknown",
    stance="supports",
    began_at=NOW + timedelta(minutes=1),
    verification="self",
    raw_capture_ids=[],
    justification="why evidence",
)
FULL = Report(
    case=CASE, questions=[QUESTION], aliases=[ALIAS], sources=[SOURCE], answers=[ANSWER], hypotheses=[HYPOTHESIS]
)
TABLES = ("source", "question", "alias", "category", "task_case", "answer", "hypothesis", "memory_item", "task_family")


def stored(svc: WriteService) -> int:
    return sum(rows(svc, table) for table in TABLES) + rows(svc, "answer", "q")


def test_a_full_report_resolves_every_reference(svc: WriteService) -> None:
    second = replace(QUESTION, ref="new:q2", template="Why {x}?")
    case = replace(
        CASE,
        questions=[
            STEP,
            ReportCaseQuestion(2, "new:q2", "Why 1?", parent_steps=[1]),
        ],
    )
    result = record_report(svc, IDENTITY, replace(FULL, case=case, questions=[QUESTION, second]))
    q1, q2, src = result.questions["new:q1"], result.questions["new:q2"], result.sources["new:s1"]

    def select(sql: str) -> list[Any]:
        return svc.conn.execute(sql).fetchall()

    assert select("select id, question_id, mapped_by from alias") == [(result.aliases[0], q1, "memory")]
    assert select(
        "select c.case_id, question_id, o.parent_question_id, o.parent_position, c.position, asked, user_input "
        "from case_question c left join case_origin o on o.case_id = c.case_id and o.position = c.position "
        "order by c.position"
    ) == [
        (result.case, q1, None, None, 0, "What is x?", "Was ist x?"),
        (result.case, q2, None, 0, 1, "Why 1?", None),
    ]
    assert select("select id, question_id, source_id from answer") == [(result.answers[0].id, q1, src)]
    assert select("select id, case_id, question_id from hypothesis") == [(result.hypotheses[0], result.case, q1)]


def test_every_entry_has_its_own_justification_occasion_and_evidence(svc: WriteService) -> None:
    capture = raw(svc)
    answer = replace(ANSWER, verification="logic", raw_capture_ids=[capture])
    result = record_report(svc, IDENTITY, replace(FULL, answers=[answer]))
    after, evidence = f"case:{result.case}", f'["{result.case}"]'
    assert svc.conn.execute(
        "select target_id, occasion, justification, evidence_json, run_kind from protocol where actor = 'memory' "
        "order by rowid"
    ).fetchall() == [
        (result.sources["new:s1"], "session:current", "why source", "[]", "evaluation"),
        (result.questions["new:q1"], "session:current", "why question", "[]", "evaluation"),
        (result.aliases[0], "session:current", "why alias", "[]", "evaluation"),
        (result.case, "session:current", "why case", "[]", "evaluation"),
        (result.answers[0].id, after, "why answer", f'["{result.case}", "{capture}"]', "evaluation"),
        (result.hypotheses[0], after, "why hypothesis", evidence, "evaluation"),
    ]


def test_a_report_with_only_a_case(svc: WriteService) -> None:
    result = record_report(svc, IDENTITY, Report(case=CASE, questions=[QUESTION]))
    assert rows(svc, "task_case") == 1 and rows(svc, "protocol") == 2
    assert (result.sources, result.aliases, result.answers, result.hypotheses) == ({}, [], [], [])


def test_existing_ids_are_used_as_they_are(svc: WriteService) -> None:
    first = record_report(svc, IDENTITY, FULL)
    question, src = first.questions["new:q1"], first.sources["new:s1"]
    result = record_report(
        svc,
        IDENTITY,
        Report(
            case=replace(CASE, questions=[replace(STEP, question=question)], follows=first.case),
            answers=[replace(ANSWER, source=src, supersedes=first.answers[0].id)],
            hypotheses=[HYPOTHESIS],
        ),
    )
    assert rows(svc, "question") == rows(svc, "source") == 1
    assert svc.conn.execute("select status from answer order by rowid").fetchall() == [("invalidated",), ("active",)]
    assert svc.conn.execute("select follows from task_case where id = ?", (result.case,)).fetchone() == (first.case,)


def test_the_captures_of_the_case_do_not_back_its_answers(svc: WriteService) -> None:
    capture = raw(svc)
    case = replace(CASE, verification="logic", raw_capture_ids=[capture])
    with pytest.raises(WriteRejected, match=r"answers\[0\]: verification 'logic' requires a raw_capture id"):
        record_report(svc, IDENTITY, replace(FULL, case=case, answers=[replace(ANSWER, verification="logic")]))
    assert stored(svc) == 0


@pytest.mark.parametrize("section", ["answers", "hypotheses"])
def test_raw_capture_ids_must_be_raw_captures(svc: WriteService, section: str) -> None:
    other = source(svc)
    [entry] = getattr(FULL, section)
    changed = {section: [replace(entry, raw_capture_ids=[other])]}
    with pytest.raises(WriteRejected, match=rf"{section}\[0\]: unknown raw_capture"):
        record_report(svc, IDENTITY, replace(FULL, **changed))
    assert rows(svc, "task_case") == 0


@pytest.mark.parametrize(
    ("report", "reason"),
    [
        (replace(FULL, questions=[replace(QUESTION, ref="q1")]), "questions[0]: ref must look like"),
        (replace(FULL, sources=[replace(SOURCE, ref="new:")]), "sources[0]: ref must look like"),
        (replace(FULL, sources=[replace(SOURCE, ref="new:q1")]), "sources[0]: duplicate reference 'new:q1'"),
        (replace(FULL, aliases=[replace(ALIAS, question="new:q9")]), "aliases[0]: unknown reference 'new:q9'"),
        (
            replace(FULL, case=replace(CASE, questions=[replace(STEP, question="new:q9")])),
            "case.questions[0]: unknown reference 'new:q9'",
        ),
        (replace(FULL, answers=[replace(ANSWER, source="new:q1")]), "answers[0]: 'new:q1' is a question, not a source"),
        (
            replace(FULL, case=replace(CASE, questions=[replace(STEP, question="new:s1")])),
            "case.questions[0]: 'new:s1' is a source, not a question",
        ),
        (replace(FULL, answers=[]), "sources[0]: new source 'new:s1' is not used by an answer"),
        (
            # an alias alone does not justify a new question
            replace(
                FULL,
                questions=[QUESTION, replace(QUESTION, ref="new:q2")],
                aliases=[replace(ALIAS, question="new:q2")],
            ),
            "questions[1]: new question 'new:q2' is not used by the case",
        ),
    ],
)
def test_wrong_references_are_rejected_before_anything_is_written(
    svc: WriteService, report: Report, reason: str
) -> None:
    with pytest.raises(WriteRejected) as e:
        record_report(svc, IDENTITY, report)
    assert reason in e.value.reason
    assert rows(svc, "protocol") == stored(svc) == 0


@pytest.mark.parametrize(
    ("report", "reason"),
    [
        (replace(FULL, sources=[replace(SOURCE, kind="web_page")]), "sources[0]: source kind"),
        (replace(FULL, questions=[replace(QUESTION, template=" ")]), "questions[0]: template must not be blank"),
        (replace(FULL, aliases=[replace(ALIAS, confidence=2)]), "aliases[0]: confidence"),
        (replace(FULL, case=replace(CASE, follows="case_9")), "case: follows: unknown task_case"),
        (replace(FULL, answers=[ANSWER, replace(ANSWER, justification="")]), "answers[1]: justification"),
        (replace(FULL, hypotheses=[replace(HYPOTHESIS, suspected_cause=None)]), "hypotheses[0]: suspected_cause"),
    ],
)
def test_one_rejected_entry_discards_the_whole_report(svc: WriteService, report: Report, reason: str) -> None:
    with pytest.raises(WriteRejected) as e:
        record_report(svc, IDENTITY, report)
    assert e.value.reason.startswith(reason)
    assert rows(svc, "protocol") == stored(svc) == 0


def test_a_rejection_also_rolls_back_the_quarantine(svc: WriteService) -> None:
    untrusted = replace(SOURCE, kind="web_page", trust="low")
    broken = replace(HYPOTHESIS, suspected_cause=None)
    with pytest.raises(WriteRejected, match="hypotheses"):
        record_report(svc, IDENTITY, replace(FULL, sources=[untrusted], hypotheses=[broken]))
    assert rows(svc, "answer", "q") == rows(svc, "memory_item", "q") == 0
    result = record_report(svc, IDENTITY, replace(FULL, sources=[untrusted]))
    assert result.answers[0].store == "quarantine" and rows(svc, "answer", "q") == 1


# ---- solution path -------------------------------------------------------------------------------

NEXT = ReportCaseQuestion(2, "new:q1", "What is y?", parent_steps=[1])
NO_ORIGIN = "name what raised it"


@pytest.mark.parametrize(
    ("steps", "reason"),
    [
        ([], "case.questions: name at least the question"),
        ([replace(STEP, step=2)], "case.questions[0]: step must be 1"),
        ([STEP, replace(NEXT, step=1)], "case.questions[1]: step must be 2"),
        ([replace(STEP, user_input=None)], f"case.questions[0]: {NO_ORIGIN}"),
        ([STEP, replace(NEXT, parent_steps=[])], f"case.questions[1]: {NO_ORIGIN}"),
        ([STEP, replace(NEXT, parent_steps=[1, 2])], "case.questions[1]: parent step 2 is not an earlier step"),
        ([STEP, replace(NEXT, parent_steps=[0])], "case.questions[1]: parent step 0 is not an earlier step"),
        (
            [replace(STEP, user_input=None, parent_questions=["q_1"])],
            "case.questions[0]: parent_questions need the case they belong to in follows",
        ),
        ([replace(STEP, asked=" ")], "case: asked must not be blank"),
        ([replace(STEP, known_items=["ans_9"])], "case: known item 'ans_9' is not an answer, a case or a lesson"),
    ],
)
def test_a_path_with_a_gap_is_rejected(svc: WriteService, steps: list[ReportCaseQuestion], reason: str) -> None:
    report = Report(case=replace(CASE, questions=steps), questions=[QUESTION] if steps else [])
    with pytest.raises(WriteRejected) as e:
        record_report(svc, IDENTITY, report)
    assert e.value.reason.startswith(reason)
    assert rows(svc, "protocol") == stored(svc) == 0


@pytest.mark.parametrize("section", ["answers", "hypotheses"])
@pytest.mark.parametrize("step", [0, 2])
def test_everything_found_or_tried_belongs_to_a_step(svc: WriteService, section: str, step: int) -> None:
    [entry] = getattr(FULL, section)
    changed = {section: [entry, replace(entry, step=step)]}
    with pytest.raises(WriteRejected, match=rf"{section}\[1\]: step {step} is not in case.questions"):
        record_report(svc, IDENTITY, replace(FULL, **changed))
    assert rows(svc, "protocol") == stored(svc) == 0


def test_the_same_question_can_be_asked_again_for_another_value(svc: WriteService) -> None:
    report = replace(
        FULL,
        case=replace(CASE, questions=[STEP, NEXT]),
        answers=[ANSWER, replace(ANSWER, step=2, content="y is 2")],
        hypotheses=[replace(HYPOTHESIS, step=2)],
    )
    result = record_report(svc, IDENTITY, report)
    first, second = solution_path(svc.conn, result.case).steps
    assert first.question_id == second.question_id and (first.asked, second.asked) == ("What is x?", "What is y?")
    assert ([s.text for s in first.solutions], [s.text for s in second.solutions]) == (["x is 1"], ["y is 2"])
    assert first.attempts == () and [a.statement for a in second.attempts] == ["x is 2"]
    assert (first.parent_steps, second.parent_steps) == ((), (1,))


def test_a_question_is_linked_with_every_solution_that_led_to_it(svc: WriteService) -> None:
    first = record_report(svc, IDENTITY, FULL)
    question = first.questions["new:q1"]
    steps = [
        replace(STEP, question=question),
        replace(NEXT, question=question),
        ReportCaseQuestion(
            3, question, "x + y?", user_input="Und zusammen?", parent_steps=[1, 2, 1], parent_questions=[question]
        ),
    ]
    result = record_report(svc, IDENTITY, Report(case=replace(CASE, questions=steps, follows=first.case)))
    third = solution_path(svc.conn, result.case).steps[2]
    assert (third.user_input, third.parent_steps) == ("Und zusammen?", (1, 2))
    assert [parent.question_id for parent in third.parent_questions] == [question]


def test_known_answers_and_cases_can_solve_a_question(svc: WriteService) -> None:
    first = record_report(svc, IDENTITY, FULL)
    known = [first.answers[0].id, first.case]
    step = replace(STEP, question=first.questions["new:q1"], known_items=[*known, first.case])
    result = record_report(svc, IDENTITY, Report(case=replace(CASE, questions=[step])))
    [path_step] = solution_path(svc.conn, result.case).steps
    assert [(s.id, s.new, s.status, s.text) for s in path_step.solutions] == [
        (known[0], False, "active", "x is 1"),
        (known[1], False, "case", "t"),
    ]


def test_the_reported_case_is_an_origin_of_its_lesson(svc: WriteService) -> None:
    first = record_report(svc, IDENTITY, FULL)
    lesson = replace(LESSON, derived_from=[first.case])
    result = record_report(svc, IDENTITY, replace(FULL, answers=[], sources=[], lessons=[lesson]))
    [lesson_id] = result.lessons
    origins = svc.conn.execute(
        "select case_id from lesson_origin where lesson_id = ? order by rowid", (lesson_id,)
    ).fetchall()
    assert origins == [(first.case,), (result.case,)]
    solved = "select position, item_id, new from case_solution where case_id = ?"
    assert svc.conn.execute(solved, (result.case,)).fetchall() == [(0, lesson_id, 1)]
    [step] = solution_path(svc.conn, result.case).steps
    assert [(s.id, s.new, s.status, s.context, s.text) for s in step.solutions] == [
        (lesson_id, True, "active", {}, "when it rains: take an umbrella")
    ]
    protocol = "select occasion, justification from protocol where target_id = ?"
    assert svc.conn.execute(protocol, (lesson_id,)).fetchall() == [(f"case:{result.case}", "why lesson")]


def test_the_reported_case_tests_a_lesson_recorded_before(svc: WriteService) -> None:
    [lesson_id] = record_report(svc, IDENTITY, replace(FULL, lessons=[LESSON])).lessons
    later = WriteService(svc.conn, clock=lambda: NOW + timedelta(hours=1), new_id=lambda prefix: f"{prefix}{uuid4()}")
    capture = raw(later)
    evidence = replace(EVIDENCE, lesson=lesson_id, verification="logic", raw_capture_ids=[capture])
    result = record_report(later, IDENTITY, replace(FULL, lesson_evidence=[evidence]))
    assert svc.conn.execute("select lesson_id, case_id, stance, verification from lesson_evidence").fetchall() == [
        (lesson_id, result.case, "supports", "logic")
    ]


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"lessons": [replace(LESSON, step=2)]}, r"lessons\[0\]: step 2 is not in case.questions"),
        ({"lessons": [replace(LESSON, content=" ")]}, r"lessons\[0\]: content must not be blank"),
        ({"lessons": [replace(LESSON, raw_capture_ids=["raw_9"])]}, r"lessons\[0\]: unknown raw_capture"),
        ({"lesson_evidence": [EVIDENCE]}, r"lesson_evidence\[0\]: 'l_unknown' is not an active lesson"),
        ({"lesson_evidence": [replace(EVIDENCE, raw_capture_ids=["raw_9"])]}, r"lesson_evidence\[0\]: unknown raw"),
    ],
)
def test_a_refused_lesson_or_evidence_discards_the_whole_report(
    svc: WriteService, change: dict[str, Any], match: str
) -> None:
    before = stored(svc)
    with pytest.raises(WriteRejected, match=match):
        record_report(svc, IDENTITY, replace(FULL, **change))
    assert stored(svc) == before


def test_a_lesson_from_an_untrusted_source_needs_the_user(svc: WriteService) -> None:
    untrusted = replace(FULL, sources=[replace(SOURCE, kind="web_page", trust="low")])
    before = stored(svc)
    with pytest.raises(
        WriteRejected, match=r"lessons\[0\]: the question of step 1 was answered from an untrusted source"
    ):
        record_report(svc, IDENTITY, replace(untrusted, lessons=[LESSON]))
    assert stored(svc) == before
    confirmed = replace(LESSON, verification="human", raw_capture_ids=[raw(svc)])
    assert len(record_report(svc, IDENTITY, replace(untrusted, lessons=[confirmed])).lessons) == 1


def test_an_untrusted_answer_affects_the_lessons_of_its_question_only(svc: WriteService) -> None:
    [first] = CASE.questions
    other = replace(QUESTION, ref="new:q2", template="Another question?")
    steps = [first, replace(first, step=2), replace(first, step=3, question="new:q2")]
    report = replace(FULL, case=replace(CASE, questions=steps), questions=[QUESTION, other])
    report = replace(report, sources=[replace(SOURCE, kind="web_page", trust="low")])
    with pytest.raises(WriteRejected, match="the question of step 2 was answered from an untrusted source"):
        record_report(svc, IDENTITY, replace(report, lessons=[replace(LESSON, step=2)]))
    assert len(record_report(svc, IDENTITY, replace(report, lessons=[replace(LESSON, step=3)])).lessons) == 1


def test_a_solution_in_quarantine_is_named_but_not_shown(svc: WriteService) -> None:
    result = record_report(svc, IDENTITY, replace(FULL, sources=[replace(SOURCE, kind="web_page", trust="low")]))
    [step] = solution_path(svc.conn, result.case).steps
    assert [(s.id, s.new, s.status, s.text) for s in step.solutions] == [
        (result.answers[0].id, True, "quarantined", "")
    ]


def test_a_follow_up_question_can_come_from_the_case_before(svc: WriteService) -> None:
    first = record_report(svc, IDENTITY, FULL)
    question = first.questions["new:q1"]
    step = replace(STEP, question=question, user_input=None, parent_questions=[question])
    case = replace(CASE, questions=[step], follows=first.case)
    result = record_report(svc, IDENTITY, Report(case=case))
    [path_step] = solution_path(svc.conn, result.case).steps
    assert path_step.parent_steps == ()  # not this case's own step with the same question
    assert path_step.parent_questions == (PathQuestion(question, "What is {x}?"),)
    broken = replace(case, questions=[replace(step, parent_questions=["q_9"])])
    with pytest.raises(WriteRejected, match=r"case.questions\[0\]: question 'q_9' is not part of case"):
        record_report(svc, IDENTITY, Report(case=broken))
