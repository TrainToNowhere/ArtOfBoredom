"""A bundled report: every entry of one task report, written in one transaction (all or nothing).

New questions and sources carry a reference ``new:<name>`` that the other entries use instead of an id. The entries are
written through the ``WriteService``, so all its checks and protocol rows apply to each of them.
"""

import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from silly_questions.store.db import transaction
from silly_questions.store.types import HypothesisOutcome, Language, Outcome, Trust, Verifiability, Verification
from silly_questions.write.service import (
    DecompositionNode,
    RecordResult,
    WriteContext,
    WriteIdentity,
    WriteRejected,
    WriteService,
)

REF_PREFIX = "new:"
_REF = re.compile(r"new:[A-Za-z0-9_-]+")
_Kind = Literal["question", "source"]


@dataclass(frozen=True)
class ReportQuestion:
    ref: str
    template: str
    params_schema: Mapping[str, Any]
    categories: Sequence[str]
    volatile: bool
    why_no_existing: str
    justification: str


@dataclass(frozen=True)
class ReportAlias:
    phrasing: str
    question: str
    confidence: float
    justification: str


@dataclass(frozen=True)
class ReportSource:
    ref: str
    kind: str
    location: str
    trust: Trust
    justification: str


@dataclass(frozen=True)
class ReportCaseQuestion:
    question: str
    parent: str | None


@dataclass(frozen=True)
class ReportCase:
    task: str
    language: Language
    questions: Sequence[ReportCaseQuestion]
    success_criterion: str | None
    criterion_set_at: datetime | None
    verifiability: Verifiability
    outcome: Outcome
    verification: Verification
    raw_capture_ids: Sequence[str]
    categories: Sequence[str]
    follows: str | None
    justification: str


@dataclass(frozen=True)
class ReportAnswer:
    question: str
    source: str
    context_values: Mapping[str, Any]
    content: str
    verification: Verification
    raw_capture_ids: Sequence[str]
    valid_from: datetime | None
    valid_to: datetime | None
    supersedes: str | None
    justification: str


@dataclass(frozen=True)
class ReportHypothesis:
    statement: str
    context_values: Mapping[str, Any]
    outcome: HypothesisOutcome
    suspected_cause: str | None
    question: str | None
    raw_capture_ids: Sequence[str]
    justification: str


@dataclass(frozen=True)
class Report:
    case: ReportCase
    questions: Sequence[ReportQuestion] = ()
    aliases: Sequence[ReportAlias] = ()
    sources: Sequence[ReportSource] = ()
    answers: Sequence[ReportAnswer] = ()
    hypotheses: Sequence[ReportHypothesis] = ()


@dataclass(frozen=True)
class ReportResult:
    """The new ids; questions and sources by their reference, everything in the order of the report."""

    case: str
    questions: Mapping[str, str]
    sources: Mapping[str, str]
    aliases: Sequence[str]
    answers: Sequence[RecordResult]
    hypotheses: Sequence[str]


def record_report(service: WriteService, identity: WriteIdentity, report: Report) -> ReportResult:
    """Write the whole report or nothing; ``WriteRejected`` names the entry that was refused."""
    _check_references(report)
    with transaction(service.conn):
        return _ReportWriter(service, identity).write(report)


# ---- references --------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Use:
    place: str
    value: str
    kind: _Kind
    needs_entry: bool = True  # False: this use alone does not justify creating the entry


def _check_references(report: Report) -> None:
    declared = _declared(report)
    uses = list(_uses(report))
    for use in uses:
        if not use.value.startswith(REF_PREFIX):
            continue
        if use.value not in declared:
            raise WriteRejected(f"{use.place}: unknown reference {use.value!r}")
        kind = declared[use.value][1]
        if kind != use.kind:
            raise WriteRejected(f"{use.place}: {use.value!r} is a {kind}, not a {use.kind}")
    used = {use.value for use in uses if use.needs_entry}
    for ref, (place, kind) in declared.items():
        if ref not in used:
            users = "the case, an answer or a hypothesis" if kind == "question" else "an answer"
            raise WriteRejected(f"{place}: new {kind} {ref!r} is not used by {users}")


def _declared(report: Report) -> dict[str, tuple[str, _Kind]]:
    """Every declared reference with its place and kind."""
    entries: list[tuple[str, _Kind, str]] = [
        *((f"questions[{i}]", "question", q.ref) for i, q in enumerate(report.questions)),
        *((f"sources[{i}]", "source", s.ref) for i, s in enumerate(report.sources)),
    ]
    declared: dict[str, tuple[str, _Kind]] = {}
    for place, kind, ref in entries:
        if not _REF.fullmatch(ref):
            raise WriteRejected(f"{place}: ref must look like 'new:q1' (letters, digits, '_' and '-')")
        if ref in declared:
            raise WriteRejected(f"{place}: duplicate reference {ref!r}")
        declared[ref] = (place, kind)
    return declared


def _uses(report: Report) -> Iterator[_Use]:
    for i, alias in enumerate(report.aliases):
        yield _Use(f"aliases[{i}]", alias.question, "question", needs_entry=False)
    for i, node in enumerate(report.case.questions):
        yield _Use(f"case.questions[{i}]", node.question, "question")
        if node.parent is not None:
            yield _Use(f"case.questions[{i}]", node.parent, "question", needs_entry=False)
    for i, answer in enumerate(report.answers):
        yield _Use(f"answers[{i}]", answer.question, "question")
        yield _Use(f"answers[{i}]", answer.source, "source")
    for i, hypothesis in enumerate(report.hypotheses):
        if hypothesis.question is not None:
            yield _Use(f"hypotheses[{i}]", hypothesis.question, "question")


# ---- writing -----------------------------------------------------------------------------------


@contextmanager
def _at(place: str) -> Iterator[None]:
    """Name the entry in the reason of a refused write."""
    try:
        yield
    except WriteRejected as exc:
        raise WriteRejected(f"{place}: {exc.reason}") from exc


class _ReportWriter:
    """Writes the entries of one report in the order of their dependencies (inside the caller's transaction)."""

    def __init__(self, service: WriteService, identity: WriteIdentity) -> None:
        self._service = service
        self._identity = identity
        self._ids: dict[str, str] = {}  # reference -> id

    def write(self, report: Report) -> ReportResult:
        sources = {source.ref: self._source(i, source) for i, source in enumerate(report.sources)}
        questions = {question.ref: self._question(i, question) for i, question in enumerate(report.questions)}
        self._ids = {**sources, **questions}
        aliases = [self._alias(i, alias) for i, alias in enumerate(report.aliases)]
        case_id = self._case(report.case)
        return ReportResult(
            case=case_id,
            questions=questions,
            sources=sources,
            aliases=aliases,
            answers=[self._answer(i, answer, case_id) for i, answer in enumerate(report.answers)],
            hypotheses=[self._hypothesis(i, hyp, case_id) for i, hyp in enumerate(report.hypotheses)],
        )

    def _id(self, value: str) -> str:
        return self._ids.get(value, value)

    def _before_case(self, justification: str) -> WriteContext:
        return self._identity.context("session:current", justification)

    def _after_case(self, case_id: str, justification: str, raw_capture_ids: Sequence[str]) -> WriteContext:
        return self._identity.context(f"case:{case_id}", justification, (case_id, *raw_capture_ids))

    def _source(self, index: int, source: ReportSource) -> str:
        with _at(f"sources[{index}]"):
            return self._service.create_source(
                self._before_case(source.justification),
                kind=source.kind,
                location=source.location,
                trust=source.trust,
            )

    def _question(self, index: int, question: ReportQuestion) -> str:
        with _at(f"questions[{index}]"):
            return self._service.create_question(
                self._before_case(question.justification),
                template=question.template,
                params_schema=question.params_schema,
                categories=question.categories,
                volatile=question.volatile,
                why_no_existing=question.why_no_existing,
            )

    def _alias(self, index: int, alias: ReportAlias) -> str:
        with _at(f"aliases[{index}]"):
            return self._service.map_alias(
                self._before_case(alias.justification),
                phrasing=alias.phrasing,
                question_id=self._id(alias.question),
                mapped_by="memory",
                confidence=alias.confidence,
            )

    def _case(self, case: ReportCase) -> str:
        nodes = [
            DecompositionNode(self._id(node.question), None if node.parent is None else self._id(node.parent), position)
            for position, node in enumerate(case.questions)
        ]
        with _at("case"):
            return self._service.record_case(
                self._before_case(case.justification),
                task=case.task,
                language=case.language,
                decomposition=nodes,
                success_criterion=case.success_criterion,
                criterion_set_at=case.criterion_set_at,
                verifiability=case.verifiability,
                outcome=case.outcome,
                verification=case.verification,
                raw_capture_ids=case.raw_capture_ids,
                categories=case.categories,
                follows=case.follows,
            )

    def _answer(self, index: int, answer: ReportAnswer, case_id: str) -> RecordResult:
        with _at(f"answers[{index}]"):
            self._service.require_raw_captures(answer.raw_capture_ids)
            return self._service.record_answer(
                self._after_case(case_id, answer.justification, answer.raw_capture_ids),
                question_id=self._id(answer.question),
                context_values=answer.context_values,
                content=answer.content,
                verification=answer.verification,
                source_id=self._id(answer.source),
                valid_from=answer.valid_from,
                valid_to=answer.valid_to,
                supersedes=answer.supersedes,
            )

    def _hypothesis(self, index: int, hypothesis: ReportHypothesis, case_id: str) -> str:
        with _at(f"hypotheses[{index}]"):
            self._service.require_raw_captures(hypothesis.raw_capture_ids)
            return self._service.record_hypothesis(
                self._after_case(case_id, hypothesis.justification, hypothesis.raw_capture_ids),
                case_id=case_id,
                statement=hypothesis.statement,
                context_values=hypothesis.context_values,
                outcome=hypothesis.outcome,
                suspected_cause=hypothesis.suspected_cause,
                question_id=None if hypothesis.question is None else self._id(hypothesis.question),
            )
