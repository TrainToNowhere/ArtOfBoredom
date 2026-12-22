"""Findings 3 and 4: secrets in free text are rejected; source trust is bound to the source kind."""

from collections.abc import Callable
from typing import Any

import pytest

from silly_questions.write.service import WriteRejected, WriteService
from tests.unit.write.test_service import ctx, question, rows, source

SECRET = "sk-ant-" + "api03-" + "a" * 40
CLEAN = "a perfectly normal sentence"


def _answer(svc: WriteService, text: str) -> None:
    q, src = question(svc), source(svc)
    svc.record_answer(
        ctx(evidence=(src,)),
        question_id=q,
        context_values={},
        content=text,
        verification="self",
        source_id=src,
    )


def _case(svc: WriteService, **kw: Any) -> str:
    args: dict[str, Any] = dict(
        task="t",
        language="en",
        decomposition=[],
        success_criterion="c",
        criterion_set_at=None,
        verifiability="logic",
        outcome="failure",
        verification="self",
        raw_capture_ids=[],
        categories=[],
    )
    args.update(kw)
    return svc.record_case(ctx(), **args)


def _hypothesis(svc: WriteService, **kw: Any) -> None:
    case_id, src = _case(svc), source(svc)
    args: dict[str, Any] = dict(case_id=case_id, statement="s", context_values={}, outcome="open", suspected_cause=None)
    args.update(kw)
    svc.record_hypothesis(ctx(evidence=(src,)), **args)


def _create_question(svc: WriteService, **kw: Any) -> None:
    args: dict[str, Any] = dict(
        template="What is {x}?", params_schema={}, categories=[], volatile=False, why_no_existing="none fits"
    )
    args.update(kw)
    svc.create_question(ctx(), **args)


def _alias(svc: WriteService, text: str) -> None:
    svc.map_alias(ctx(), phrasing=text, question_id=question(svc), mapped_by="memory", confidence=0.5)


def _term(svc: WriteService, **kw: Any) -> None:
    args: dict[str, Any] = dict(source_term="Anmeldung", target_term="login", definition="d", context="c")
    args.update(kw)
    svc.propose_term(ctx(), **args)


# (field name in the message, writer taking the service and the text to put into that field, table that must stay empty)
_CASES: list[tuple[str, Callable[[WriteService, str], None], str]] = [
    ("content", _answer, "answer"),
    ("task", lambda s, t: _case(s, task=t), "task_case"),
    ("success_criterion", lambda s, t: _case(s, success_criterion=t), "task_case"),
    ("statement", lambda s, t: _hypothesis(s, statement=t), "hypothesis"),
    ("suspected_cause", lambda s, t: _hypothesis(s, suspected_cause=t, outcome="refuted"), "hypothesis"),
    ("template", lambda s, t: _create_question(s, template=t), "question"),
    ("why_no_existing", lambda s, t: _create_question(s, why_no_existing=t), "question"),
    ("phrasing", _alias, "alias"),
    ("source_term", lambda s, t: _term(s, source_term=t), "term"),
    ("target_term", lambda s, t: _term(s, target_term=t), "term"),
    ("definition", lambda s, t: _term(s, definition=t), "term"),
    ("context", lambda s, t: _term(s, context=t), "term"),
    (
        "location",
        lambda s, t: s.create_source(ctx(), kind="own_execution", location=t, trust="high"),
        "source",
    ),
]


@pytest.mark.parametrize(("field", "write", "table"), _CASES, ids=[c[0] for c in _CASES])
def test_secret_in_free_text_is_rejected_and_nothing_is_stored(
    svc: WriteService, field: str, write: Callable[[WriteService, str], None], table: str
) -> None:
    with pytest.raises(WriteRejected) as exc:
        write(svc, f"use {SECRET} here")
    assert SECRET not in exc.value.reason and "api03" not in exc.value.reason
    assert f"'{field}'" in exc.value.reason and "anthropic_key" in exc.value.reason
    # Prerequisite rows (question, source, case) may exist, but the target table is empty and no stored text leaks.
    assert rows(svc, table) == 0
    assert not any("api03" in line for line in svc.conn.iterdump())


@pytest.mark.parametrize(("field", "write", "table"), _CASES, ids=[c[0] for c in _CASES])
def test_normal_text_in_free_text_is_accepted(
    svc: WriteService, field: str, write: Callable[[WriteService, str], None], table: str
) -> None:
    write(svc, CLEAN)
    assert rows(svc, table) >= 1


def test_secret_in_justification_is_rejected(svc: WriteService) -> None:
    with pytest.raises(WriteRejected, match="justification"):
        svc.create_source(
            ctx(justification=f"because {SECRET}"), kind="own_execution", location="session:s", trust="high"
        )
    assert rows(svc, "source") == 0 and rows(svc, "protocol") == 0


# ---- finding 4: trust by kind -------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["web_page", "file", "mail", "docs", "anything-else"])
@pytest.mark.parametrize("trust", ["high", "medium"])
def test_untrusted_kinds_cannot_claim_high_or_medium_trust(svc: WriteService, kind: str, trust: str) -> None:
    with pytest.raises(WriteRejected, match="trust"):
        svc.create_source(ctx(), kind=kind, location="https://example.org", trust=trust)  # type: ignore[arg-type]
    assert rows(svc, "source") == 0 and rows(svc, "protocol") == 0


@pytest.mark.parametrize("kind", ["own_execution", "test", "human"])
@pytest.mark.parametrize("trust", ["high", "medium", "low", "unknown"])
def test_trusted_kinds_accept_every_trust(svc: WriteService, kind: str, trust: str) -> None:
    assert svc.create_source(ctx(), kind=kind, location="session:s", trust=trust)  # type: ignore[arg-type]


@pytest.mark.parametrize("kind", ["web_page", "file", "mail", "docs", "anything-else"])
@pytest.mark.parametrize("trust", ["low", "unknown"])
def test_any_kind_accepts_low_or_unknown_trust(svc: WriteService, kind: str, trust: str) -> None:
    assert svc.create_source(ctx(), kind=kind, location="https://example.org", trust=trust)  # type: ignore[arg-type]


def test_answer_citing_untrusted_web_source_goes_to_quarantine(svc: WriteService) -> None:
    src = svc.create_source(ctx(), kind="web_page", location="https://example.org", trust="low")
    q = question(svc)
    result = svc.record_answer(
        ctx(evidence=(src,)),
        question_id=q,
        context_values={},
        content="from the web",
        verification="self",
        source_id=src,
    )
    assert result.store == "quarantine"
