from dataclasses import replace
from typing import Any

import pytest

from silly_questions.write.report import (
    Report,
    ReportAlias,
    ReportAnswer,
    ReportCase,
    ReportCaseQuestion,
    ReportHypothesis,
    ReportQuestion,
    ReportSource,
    record_report,
)
from silly_questions.write.service import WriteIdentity, WriteRejected, WriteService
from tests.unit.write.test_service import raw, rows, source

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
CASE = ReportCase(
    task="t",
    language="de",
    questions=[ReportCaseQuestion("new:q1", None)],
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
    question="new:q1",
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
    question="new:q1",
    raw_capture_ids=[],
    justification="why hypothesis",
)
FULL = Report(
    case=CASE, questions=[QUESTION], aliases=[ALIAS], sources=[SOURCE], answers=[ANSWER], hypotheses=[HYPOTHESIS]
)
TABLES = ("source", "question", "alias", "category", "task_case", "answer", "hypothesis", "memory_item", "task_family")


def stored(svc: WriteService) -> int:
    return sum(rows(svc, table) for table in TABLES) + rows(svc, "answer", "q")


def test_a_full_report_resolves_every_reference(svc: WriteService) -> None:
    second = replace(QUESTION, ref="new:q2", template="Why {x}?")
    case = replace(CASE, questions=[ReportCaseQuestion("new:q1", None), ReportCaseQuestion("new:q2", "new:q1")])
    result = record_report(svc, IDENTITY, replace(FULL, case=case, questions=[QUESTION, second]))
    q1, q2, src = result.questions["new:q1"], result.questions["new:q2"], result.sources["new:s1"]

    def select(sql: str) -> list[Any]:
        return svc.conn.execute(sql).fetchall()

    assert select("select id, question_id, mapped_by from alias") == [(result.aliases[0], q1, "memory")]
    assert select("select case_id, question_id, parent_question_id, position from case_question order by position") == [
        (result.case, q1, None, 0),
        (result.case, q2, q1, 1),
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
    result = record_report(svc, IDENTITY, Report(case=replace(CASE, questions=[])))
    assert rows(svc, "task_case") == 1 and rows(svc, "protocol") == 1
    assert (result.questions, result.sources, result.aliases, result.answers, result.hypotheses) == ({}, {}, [], [], [])


def test_existing_ids_are_used_as_they_are(svc: WriteService) -> None:
    first = record_report(svc, IDENTITY, FULL)
    question, src = first.questions["new:q1"], first.sources["new:s1"]
    result = record_report(
        svc,
        IDENTITY,
        Report(
            case=replace(CASE, questions=[ReportCaseQuestion(question, None)], follows=first.case),
            answers=[replace(ANSWER, question=question, source=src, supersedes=first.answers[0].id)],
            hypotheses=[replace(HYPOTHESIS, question=None)],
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
            replace(FULL, case=replace(CASE, questions=[ReportCaseQuestion("new:q1", "new:q9")])),
            "case.questions[0]: unknown reference 'new:q9'",
        ),
        (replace(FULL, answers=[replace(ANSWER, source="new:q1")]), "answers[0]: 'new:q1' is a question, not a source"),
        (
            replace(FULL, hypotheses=[replace(HYPOTHESIS, question="new:s1")]),
            "hypotheses[0]: 'new:s1' is a source, not a question",
        ),
        (replace(FULL, answers=[]), "sources[0]: new source 'new:s1' is not used by an answer"),
        (
            # an alias and a parent alone do not justify a new question
            replace(
                FULL,
                questions=[QUESTION, replace(QUESTION, ref="new:q2")],
                aliases=[replace(ALIAS, question="new:q2")],
                case=replace(CASE, questions=[ReportCaseQuestion("new:q1", "new:q2")]),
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
