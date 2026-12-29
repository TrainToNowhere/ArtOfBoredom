import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from silly_questions.store.db import open_store
from silly_questions.store.types import Redaction
from silly_questions.write.service import (
    DecompositionNode,
    WriteContext,
    WriteRejected,
    WriteService,
)

NOW = datetime(2026, 12, 22, tzinfo=UTC)


def ctx(**kw: Any) -> WriteContext:
    base: dict[str, Any] = dict(
        actor="memory", session_id="s", agent_type="memory", occasion="case:c0", justification="needed for the test"
    )
    base.update(kw)
    return WriteContext(**base)


HOOK = dict(actor="hook", justification="automatic raw capture", occasion="session:s")


def rows(svc: WriteService, table: str, schema: str = "main") -> int:
    return int(svc.conn.execute(f"select count(*) from {schema}.{table}").fetchone()[0])


def question(svc: WriteService) -> str:
    return svc.create_question(
        ctx(),
        template="What is {x}?",
        params_schema={},
        categories=[],
        volatile=False,
        why_no_existing="no candidate matched",
    )


def source(svc: WriteService, trust: Any = "high") -> str:
    return svc.create_source(ctx(), kind="own_execution", location="session:s", trust=trust)


def raw(svc: WriteService, **kw: Any) -> str:
    args: dict[str, Any] = dict(
        session_id="s",
        kind="transcript",
        byte_start=0,
        byte_end=5,
        content="tests passed",
        language="en",
        redactions=[],
    )
    args.update(kw)
    return svc.append_raw_capture(ctx(**HOOK), **args)


def case(svc: WriteService, **kw: Any) -> str:
    args: dict[str, Any] = dict(
        task="t",
        language="en",
        decomposition=[],
        success_criterion="c",
        criterion_set_at=NOW,
        verifiability="logic",
        outcome="failure",
        verification="self",
        raw_capture_ids=[],
        categories=[],
    )
    args.update(kw)
    return svc.record_case(ctx(), **args)


def test_missing_justification_is_rejected_and_nothing_is_written(svc: WriteService) -> None:
    with pytest.raises(WriteRejected):
        svc.create_source(ctx(justification="  "), kind="own_execution", location="session:s", trust="high")
    assert rows(svc, "source") == 0 and rows(svc, "protocol") == 0


def test_write_creates_protocol_row(svc: WriteService) -> None:
    sid = svc.create_source(ctx(), kind="own_execution", location="session:s", trust="high")
    assert svc.conn.execute("select actor, operation, target_id, justification from protocol").fetchone() == (
        "memory",
        "create",
        sid,
        "needed for the test",
    )


def test_write_and_protocol_are_atomic(svc: WriteService, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: object, **__: object) -> None:
        raise RuntimeError("protocol failure")

    monkeypatch.setattr(svc, "_append_protocol", boom)
    with pytest.raises(RuntimeError):
        svc.create_source(ctx(), kind="own_execution", location="x", trust="high")
    assert rows(svc, "source") == 0


def test_new_question_needs_reason_why_no_existing_fits(svc: WriteService) -> None:
    with pytest.raises(WriteRejected):
        svc.create_question(
            ctx(), template="What is {x}?", params_schema={}, categories=[], volatile=False, why_no_existing=""
        )


def test_answer_needs_evidence(svc: WriteService) -> None:
    src = svc.create_source(ctx(), kind="own_execution", location="session:s", trust="high")
    with pytest.raises(WriteRejected):
        svc.record_answer(
            ctx(), question_id=question(svc), context_values={}, content="42", verification="self", source_id=src
        )


def test_low_trust_answer_goes_to_quarantine(svc: WriteService) -> None:
    src = svc.create_source(ctx(), kind="web_page", location="https://example.org", trust="unknown")
    res = svc.record_answer(
        ctx(evidence=(src,)),
        question_id=question(svc),
        context_values={},
        content="42",
        verification="none",
        source_id=src,
    )
    assert res.store == "quarantine"
    assert rows(svc, "answer", "q") == 1 and rows(svc, "answer") == 0


def test_confirmed_verification_needs_raw_evidence(svc: WriteService) -> None:
    src = svc.create_source(ctx(), kind="own_execution", location="session:s", trust="high")
    q = question(svc)
    with pytest.raises(WriteRejected):
        svc.record_answer(
            ctx(evidence=(src,)), question_id=q, context_values={}, content="42", verification="logic", source_id=src
        )
    raw = svc.append_raw_capture(
        ctx(**HOOK),
        session_id="s",
        kind="transcript",
        byte_start=0,
        byte_end=5,
        content="tests passed",
        language="en",
        redactions=[],
    )
    res = svc.record_answer(
        ctx(evidence=(src, raw)), question_id=q, context_values={}, content="42", verification="logic", source_id=src
    )
    assert res.store == "main"


def test_hook_actor_may_only_append_raw_capture(svc: WriteService) -> None:
    with pytest.raises(WriteRejected):
        svc.create_source(ctx(**HOOK), kind="own_execution", location="x", trust="high")
    with pytest.raises(WriteRejected):
        svc.append_raw_capture(
            ctx(),
            session_id="s",
            kind="transcript",
            byte_start=0,
            byte_end=1,
            content="x",
            language="en",
            redactions=[],
        )


def test_raw_capture_can_advance_offset_atomically(svc: WriteService) -> None:
    svc.append_raw_capture(
        ctx(**HOOK),
        session_id="s",
        kind="transcript",
        byte_start=0,
        byte_end=9,
        content="x",
        language="und",
        redactions=[],
        advance_offset=True,
    )
    assert svc.conn.execute("select byte_offset from capture_offset where session_id='s'").fetchone()[0] == 9


def test_refuted_hypothesis_needs_suspected_cause(svc: WriteService) -> None:
    src = svc.create_source(ctx(), kind="own_execution", location="session:s", trust="high")
    case = svc.record_case(
        ctx(),
        task="t",
        language="en",
        decomposition=[],
        success_criterion="c",
        criterion_set_at=NOW,
        verifiability="logic",
        outcome="failure",
        verification="self",
        raw_capture_ids=[],
        categories=[],
    )
    with pytest.raises(WriteRejected):
        svc.record_hypothesis(
            ctx(evidence=(src,)),
            case_id=case,
            statement="h",
            context_values={},
            outcome="refuted",
            suspected_cause=None,
        )


def test_supersede_invalidates_old_answer_without_changing_content(svc: WriteService) -> None:
    src = svc.create_source(ctx(), kind="own_execution", location="session:s", trust="high")
    q = question(svc)
    old = svc.record_answer(
        ctx(evidence=(src,)), question_id=q, context_values={}, content="41", verification="self", source_id=src
    )
    svc.record_answer(
        ctx(evidence=(src,)),
        question_id=q,
        context_values={},
        content="42",
        verification="self",
        source_id=src,
        supersedes=old.id,
    )
    assert svc.conn.execute("select content, status from answer where id=?", (old.id,)).fetchone() == (
        "41",
        "invalidated",
    )


# ---- additional tests -----------------------------------------------------------------------------


def test_blank_occasion_is_rejected(svc: WriteService) -> None:
    with pytest.raises(WriteRejected, match="occasion"):
        source_args = dict(kind="test", location="l", trust="high")
        svc.create_source(ctx(occasion=" "), **source_args)  # type: ignore[arg-type]
    assert rows(svc, "protocol") == 0


def test_invalid_actor_and_run_kind_are_rejected(svc: WriteService) -> None:
    with pytest.raises(WriteRejected, match="actor"):
        svc.create_source(ctx(actor="root"), kind="test", location="l", trust="high")
    with pytest.raises(WriteRejected, match="run_kind"):
        svc.create_source(ctx(run_kind="prod"), kind="test", location="l", trust="high")


def test_invalid_enum_value_is_rejected(svc: WriteService) -> None:
    with pytest.raises(WriteRejected, match="trust"):
        source(svc, trust="bogus")
    assert rows(svc, "source") == 0


def test_blank_source_fields_are_rejected(svc: WriteService) -> None:
    with pytest.raises(WriteRejected):
        svc.create_source(ctx(), kind="", location="l", trust="high")
    with pytest.raises(WriteRejected):
        svc.create_source(ctx(), kind="test", location=" ", trust="high")


def test_service_actor_may_only_assign_family(svc: WriteService) -> None:
    with pytest.raises(WriteRejected, match="service"):
        svc.create_source(ctx(actor="service"), kind="test", location="l", trust="high")
    c = case(svc)
    fam = svc.assign_family(ctx(actor="service"), case_id=c, family_id=None)
    assert fam.startswith("fam")


def test_hook_actor_needs_the_fixed_justification(svc: WriteService) -> None:
    with pytest.raises(WriteRejected, match="justification"):
        svc.append_raw_capture(
            ctx(**{**HOOK, "justification": "because"}),
            session_id="s",
            kind="transcript",
            byte_start=0,
            byte_end=1,
            content="x",
            language="en",
            redactions=[],
        )
    assert rows(svc, "raw_capture") == 0


def test_hook_cannot_assign_family(svc: WriteService) -> None:
    c = case(svc)
    with pytest.raises(WriteRejected, match="hook"):
        svc.assign_family(ctx(**HOOK), case_id=c, family_id=None)


def test_raw_capture_stores_redactions_and_protocol(svc: WriteService) -> None:
    rid = raw(svc, redactions=[Redaction("token", 1, 3)])
    assert json.loads(svc.conn.execute("select redactions_json from raw_capture").fetchone()[0]) == [
        {"kind": "token", "start": 1, "end": 3}
    ]
    assert svc.conn.execute("select actor, operation, target_id from protocol").fetchone() == (
        "hook",
        "raw_capture",
        rid,
    )
    assert rows(svc, "capture_offset") == 0


def test_raw_capture_offset_is_overwritten(svc: WriteService) -> None:
    raw(svc, byte_end=5, advance_offset=True)
    raw(svc, byte_start=5, byte_end=12, advance_offset=True)
    assert svc.conn.execute("select byte_offset from capture_offset").fetchall() == [(12,)]


@pytest.mark.parametrize(
    "kw",
    [
        dict(byte_start=-1),
        dict(byte_start=5, byte_end=1),
        dict(redactions=[Redaction("x", 3, 1)]),
        dict(redactions=[Redaction("x", -1, 1)]),
        dict(kind="bogus"),
        dict(language="fr"),
        dict(session_id=" "),
    ],
)
def test_invalid_raw_capture_is_rejected(svc: WriteService, kw: dict[str, Any]) -> None:
    with pytest.raises(WriteRejected):
        raw(svc, **kw)
    assert rows(svc, "raw_capture") == 0 and rows(svc, "protocol") == 0


def test_create_question_with_categories_reuses_category(svc: WriteService) -> None:
    kw: dict[str, Any] = dict(params_schema={"x": "string"}, volatile=True, why_no_existing="none fits")
    q1 = svc.create_question(ctx(), template="A {x}?", categories=["git", "ops", "git"], **kw)
    q2 = svc.create_question(ctx(), template="B {x}?", categories=["git"], **kw)
    assert rows(svc, "category") == 2
    assert rows(svc, "question_category") == 3
    assert svc.conn.execute(
        "select volatile, params_schema_json, why_no_existing from question where id=?", (q1,)
    ).fetchone() == (1, '{"x": "string"}', "none fits")
    assert q2 != q1


def test_create_question_rejects_blank_template_category_and_bad_schema(svc: WriteService) -> None:
    kw: dict[str, Any] = dict(params_schema={}, categories=[], volatile=False, why_no_existing="x")
    with pytest.raises(WriteRejected):
        svc.create_question(ctx(), template=" ", **{**kw})
    with pytest.raises(WriteRejected, match="category"):
        svc.create_question(ctx(), template="t", **{**kw, "categories": [" "]})
    with pytest.raises(WriteRejected, match="JSON"):
        svc.create_question(ctx(), template="t", **{**kw, "params_schema": {"x": object()}})
    assert rows(svc, "question") == 0 and rows(svc, "category") == 0 and rows(svc, "protocol") == 0


def test_map_alias_normalizes_and_is_idempotent(svc: WriteService) -> None:
    q = question(svc)
    a1 = svc.map_alias(ctx(), phrasing="  What IS x?? ", question_id=q, mapped_by="memory", confidence=0.8)
    a2 = svc.map_alias(ctx(), phrasing="what is x", question_id=q, mapped_by="human", confidence=1.0)
    assert a1 == a2
    assert rows(svc, "alias") == 1
    assert svc.conn.execute("select phrasing from alias").fetchone()[0] == "what is x"
    assert svc.conn.execute("select count(*) from protocol where target_id=?", (a1,)).fetchone()[0] == 1


@pytest.mark.parametrize("confidence", [-0.1, 1.1, float("nan")])
def test_map_alias_confidence_bounds(svc: WriteService, confidence: float) -> None:
    with pytest.raises(WriteRejected, match="confidence"):
        svc.map_alias(ctx(), phrasing="x", question_id=question(svc), mapped_by="exact", confidence=confidence)
    assert rows(svc, "alias") == 0


def test_map_alias_boundary_confidences_are_accepted(svc: WriteService) -> None:
    q = question(svc)
    svc.map_alias(ctx(), phrasing="a", question_id=q, mapped_by="exact", confidence=0.0)
    svc.map_alias(ctx(), phrasing="b", question_id=q, mapped_by="exact", confidence=1.0)
    assert rows(svc, "alias") == 2


def test_map_alias_rejects_unknown_inactive_blank_and_bad_mapper(svc: WriteService) -> None:
    q = question(svc)
    with pytest.raises(WriteRejected, match="unknown question"):
        svc.map_alias(ctx(), phrasing="x", question_id="nope", mapped_by="exact", confidence=1)
    svc.conn.execute("update question set status='merged' where id=?", (q,))
    with pytest.raises(WriteRejected, match="not active"):
        svc.map_alias(ctx(), phrasing="x", question_id=q, mapped_by="exact", confidence=1)
    with pytest.raises(WriteRejected, match="phrasing"):
        svc.map_alias(ctx(), phrasing=" ?! ", question_id=q, mapped_by="exact", confidence=1)
    with pytest.raises(WriteRejected, match="mapped_by"):
        svc.map_alias(ctx(), phrasing="x", question_id=q, mapped_by="robot", confidence=1)  # type: ignore[arg-type]
    assert rows(svc, "alias") == 0


def test_answer_protocol_has_evidence_json_and_validity(svc: WriteService) -> None:
    src = source(svc)
    q = question(svc)
    res = svc.record_answer(
        ctx(evidence=(src,)),
        question_id=q,
        context_values={"os": "linux"},
        content="42",
        verification="self",
        source_id=src,
        valid_from=NOW,
        valid_to=NOW,
    )
    assert res.store == "main"
    assert svc.conn.execute("select kind from memory_item where id=?", (res.id,)).fetchone()[0] == "answer"
    assert svc.conn.execute("select context_json, valid_from, recorded_at from answer").fetchone() == (
        '{"os": "linux"}',
        "2026-12-22T00:00:00Z",
        "2026-12-22T00:00:00Z",
    )
    assert svc.conn.execute("select evidence_json from protocol where target_id=?", (res.id,)).fetchone()[0] == (
        json.dumps([src])
    )


@pytest.mark.parametrize("trust", ["low", "unknown"])
def test_quarantined_answer_has_item_in_quarantine_only(svc: WriteService, trust: str) -> None:
    src = source(svc, trust)
    res = svc.record_answer(
        ctx(evidence=(src,)),
        question_id=question(svc),
        context_values={},
        content="x",
        verification="none",
        source_id=src,
    )
    assert rows(svc, "memory_item", "q") == 1 and rows(svc, "memory_item") == 0
    assert svc.conn.execute("select 1 from protocol where target_id=?", (res.id,)).fetchone() is not None


def test_answer_with_medium_trust_goes_to_main(svc: WriteService) -> None:
    src = source(svc, "medium")
    res = svc.record_answer(
        ctx(evidence=(src,)),
        question_id=question(svc),
        context_values={},
        content="x",
        verification="none",
        source_id=src,
    )
    assert res.store == "main"


def test_answer_rejections_write_nothing(svc: WriteService) -> None:
    src = source(svc)
    q = question(svc)
    base: dict[str, Any] = dict(question_id=q, context_values={}, content="42", verification="self", source_id=src)
    before = rows(svc, "protocol")
    bad: list[tuple[WriteContext, dict[str, Any]]] = [
        (ctx(evidence=("ghost",)), {}),
        (ctx(evidence=(src,)), {"question_id": "nope"}),
        (ctx(evidence=(src,)), {"source_id": "nope"}),
        (ctx(evidence=(src,)), {"content": " "}),
        (ctx(evidence=(src,)), {"verification": "maybe"}),
        (ctx(evidence=(src,)), {"context_values": {"x": object()}}),
        (ctx(evidence=(src,)), {"valid_from": NOW, "valid_to": datetime(2026, 1, 1, tzinfo=UTC)}),
        (ctx(evidence=(src,)), {"valid_from": datetime(2026, 1, 1)}),
        (ctx(evidence=(src,)), {"supersedes": "nope"}),
    ]
    for c, override in bad:
        with pytest.raises(WriteRejected):
            svc.record_answer(c, **{**base, **override})
    assert rows(svc, "answer") == 0 and rows(svc, "memory_item") == 0 and rows(svc, "protocol") == before


def test_human_verification_needs_raw_even_with_other_evidence(svc: WriteService) -> None:
    src = source(svc)
    with pytest.raises(WriteRejected, match="raw_capture"):
        svc.record_answer(
            ctx(evidence=(src,)),
            question_id=question(svc),
            context_values={},
            content="x",
            verification="human",
            source_id=src,
        )


def test_supersede_logs_invalidate_protocol_row_and_links(svc: WriteService) -> None:
    src = source(svc)
    q = question(svc)
    old = svc.record_answer(
        ctx(evidence=(src,)), question_id=q, context_values={}, content="41", verification="self", source_id=src
    )
    new = svc.record_answer(
        ctx(evidence=(src,)),
        question_id=q,
        context_values={},
        content="42",
        verification="self",
        source_id=src,
        supersedes=old.id,
    )
    assert svc.conn.execute(
        "select status, invalidated_at, supersedes from answer where id=?", (old.id,)
    ).fetchone() == ("invalidated", "2026-12-22T00:00:00Z", None)
    assert svc.conn.execute("select status, supersedes from answer where id=?", (new.id,)).fetchone() == (
        "active",
        old.id,
    )
    assert svc.conn.execute(
        "select operation, version_before, version_after from protocol where target_id=?", (old.id,)
    ).fetchall() == [("create", None, None), ("invalidate", "active", "invalidated")]


def test_supersede_must_be_active_answer_of_same_question(svc: WriteService) -> None:
    src = source(svc)
    q1, q2 = question(svc), question(svc)
    other = svc.record_answer(
        ctx(evidence=(src,)), question_id=q1, context_values={}, content="a", verification="self", source_id=src
    )
    with pytest.raises(WriteRejected, match="supersedes"):
        svc.record_answer(
            ctx(evidence=(src,)),
            question_id=q2,
            context_values={},
            content="b",
            verification="self",
            source_id=src,
            supersedes=other.id,
        )
    new = svc.record_answer(
        ctx(evidence=(src,)),
        question_id=q1,
        context_values={},
        content="c",
        verification="self",
        source_id=src,
        supersedes=other.id,
    )
    with pytest.raises(WriteRejected, match="supersedes"):
        svc.record_answer(
            ctx(evidence=(src,)),
            question_id=q1,
            context_values={},
            content="d",
            verification="self",
            source_id=src,
            supersedes=other.id,
        )
    assert new.store == "main"


def test_supersede_in_quarantine_stays_in_quarantine(svc: WriteService) -> None:
    src = source(svc, "low")
    q = question(svc)
    old = svc.record_answer(
        ctx(evidence=(src,)), question_id=q, context_values={}, content="1", verification="none", source_id=src
    )
    svc.record_answer(
        ctx(evidence=(src,)),
        question_id=q,
        context_values={},
        content="2",
        verification="none",
        source_id=src,
        supersedes=old.id,
    )
    assert svc.conn.execute("select status from q.answer where id=?", (old.id,)).fetchone()[0] == "invalidated"


def test_supersede_cannot_cross_stores(svc: WriteService) -> None:
    good, bad = source(svc), source(svc, "low")
    q = question(svc)
    old = svc.record_answer(
        ctx(evidence=(good,)), question_id=q, context_values={}, content="1", verification="self", source_id=good
    )
    with pytest.raises(WriteRejected, match="supersedes"):
        svc.record_answer(
            ctx(evidence=(bad,)),
            question_id=q,
            context_values={},
            content="2",
            verification="none",
            source_id=bad,
            supersedes=old.id,
        )


def test_case_with_decomposition_raw_and_categories(svc: WriteService) -> None:
    q1, q2 = question(svc), question(svc)
    r = raw(svc)
    cid = case(
        svc,
        decomposition=[DecompositionNode(q1, None, 0), DecompositionNode(q2, q1, 1)],
        raw_capture_ids=[r, r],
        categories=["git", "git"],
        verification="logic",
    )
    assert svc.conn.execute(
        "select question_id, parent_question_id, position from case_question order by position"
    ).fetchall() == [(q1, None, 0), (q2, q1, 1)]
    assert svc.conn.execute("select capture_id from case_raw where case_id=?", (cid,)).fetchall() == [(r,)]
    assert rows(svc, "item_category") == 1
    assert svc.conn.execute("select kind from memory_item where id=?", (cid,)).fetchone()[0] == "case"
    assert svc.conn.execute("select run_kind, criterion_set_at from task_case").fetchone() == (
        "real",
        "2026-12-22T00:00:00Z",
    )
    assert svc.conn.execute("select operation from protocol where target_id=?", (cid,)).fetchall() == [("create",)]


def test_case_run_kind_comes_from_context(svc: WriteService) -> None:
    svc.record_case(
        ctx(run_kind="evaluation"),
        task="t",
        language="de",
        decomposition=[],
        success_criterion=None,
        criterion_set_at=None,
        verifiability="none",
        outcome="open",
        verification="none",
        raw_capture_ids=[],
        categories=[],
    )
    assert svc.conn.execute("select run_kind from task_case").fetchone()[0] == "evaluation"
    assert svc.conn.execute("select run_kind from protocol").fetchone()[0] == "evaluation"


def test_a_follow_up_case_names_the_case_it_continues(svc: WriteService) -> None:
    first = case(svc)
    second = case(svc, follows=first)
    assert svc.conn.execute("select id, follows from task_case order by follows nulls first").fetchall() == [
        (first, None),
        (second, first),
    ]


def test_a_follow_up_must_continue_a_case_of_the_same_run_kind(svc: WriteService) -> None:
    real = case(svc)
    with pytest.raises(WriteRejected, match="follows"):
        svc.record_case(
            ctx(run_kind="evaluation"),
            task="t",
            language="en",
            decomposition=[],
            success_criterion=None,
            criterion_set_at=None,
            verifiability="none",
            outcome="open",
            verification="none",
            raw_capture_ids=[],
            categories=[],
            follows=real,
        )
    assert rows(svc, "task_case") == 1


def test_case_rejections_write_nothing(svc: WriteService) -> None:
    q = question(svc)
    before = rows(svc, "protocol")
    bad: list[dict[str, Any]] = [
        dict(verification="logic"),
        dict(verification="human", raw_capture_ids=[]),
        dict(raw_capture_ids=["ghost"]),
        dict(decomposition=[DecompositionNode("ghost", None, 0)]),
        dict(decomposition=[DecompositionNode(q, "ghost", 0)]),
        dict(decomposition=[DecompositionNode(q, None, -1)]),
        dict(decomposition=[DecompositionNode(q, None, 0, user_input=" ")]),
        dict(decomposition=[DecompositionNode(q, None, 0, user_input="password=hunter2secret")]),
        dict(decomposition=[DecompositionNode(q, None, 0, known_item_ids=["ghost"])]),
        dict(task=" "),
        dict(language="fr"),
        dict(verifiability="x"),
        dict(outcome="x"),
        dict(verification="x"),
        dict(criterion_set_at=datetime(2026, 1, 1)),
        dict(categories=[""]),
        dict(follows="ghost"),
    ]
    for kw in bad:
        with pytest.raises(WriteRejected):
            case(svc, **kw)
    with pytest.raises(WriteRejected, match="unknown evidence"):
        svc.record_case(
            ctx(evidence=("ghost",)),
            task="t",
            language="en",
            decomposition=[],
            success_criterion=None,
            criterion_set_at=None,
            verifiability="none",
            outcome="open",
            verification="none",
            raw_capture_ids=[],
            categories=[],
        )
    assert rows(svc, "task_case") == 0 and rows(svc, "memory_item") == 0 and rows(svc, "task_family") == 0
    assert rows(svc, "protocol") == before


def test_duplicate_decomposition_position_is_rejected_not_integrity_error(svc: WriteService) -> None:
    q = question(svc)
    with pytest.raises(WriteRejected, match="constraint"):
        case(svc, decomposition=[DecompositionNode(q, None, 0), DecompositionNode(q, None, 0)])
    assert rows(svc, "task_case") == 0 and rows(svc, "task_family") == 0


def test_assign_family_create_reuse_and_unknown(svc: WriteService) -> None:
    c1, c2 = case(svc), case(svc)
    fam = svc.assign_family(ctx(actor="service"), case_id=c1, family_id=None)
    assert svc.assign_family(ctx(actor="service"), case_id=c2, family_id=fam) == fam
    fams = svc.conn.execute("select family_id from task_case order by id").fetchall()
    assert fams == [(fam,), (fam,)]
    with pytest.raises(WriteRejected, match="task_family"):
        svc.assign_family(ctx(actor="service"), case_id=c1, family_id="ghost")
    with pytest.raises(WriteRejected, match="unknown case"):
        svc.assign_family(ctx(actor="service"), case_id="ghost", family_id=None)
    assert svc.conn.execute("select family_id from task_case where id=?", (c1,)).fetchone()[0] == fam
    last = svc.conn.execute(
        "select operation, version_after from protocol where target_id=? order by rowid desc", (c2,)
    ).fetchone()
    assert last == ("change", fam)


def test_assign_family_protocol_records_old_and_new_family(svc: WriteService) -> None:
    c = case(svc)
    old = svc.conn.execute("select family_id from task_case").fetchone()[0]
    new = svc.assign_family(ctx(actor="service"), case_id=c, family_id=None)
    assert svc.conn.execute(
        "select version_before, version_after from protocol where operation='change'"
    ).fetchone() == (old, new)


def test_hypothesis_is_recorded_with_protocol(svc: WriteService) -> None:
    src = source(svc)
    q = question(svc)
    c = case(svc)
    hid = svc.record_hypothesis(
        ctx(evidence=(src,)),
        case_id=c,
        statement="h",
        context_values={"a": 1},
        outcome="refuted",
        suspected_cause="cache",
        question_id=q,
    )
    assert svc.conn.execute(
        "select question_id, outcome, suspected_cause, context_json from hypothesis"
    ).fetchone() == (q, "refuted", "cache", '{"a": 1}')
    assert svc.conn.execute("select operation from protocol where target_id=?", (hid,)).fetchone() == ("create",)
    svc.record_hypothesis(
        ctx(evidence=(src,)), case_id=c, statement="h2", context_values={}, outcome="confirmed", suspected_cause=None
    )
    assert rows(svc, "hypothesis") == 2


def test_hypothesis_rejections(svc: WriteService) -> None:
    src = source(svc)
    c = case(svc)
    base: dict[str, Any] = dict(case_id=c, statement="h", context_values={}, outcome="open", suspected_cause=None)
    for c_, override in [
        (ctx(), {}),
        (ctx(evidence=("ghost",)), {}),
        (ctx(evidence=(src,)), {"case_id": "ghost"}),
        (ctx(evidence=(src,)), {"question_id": "ghost"}),
        (ctx(evidence=(src,)), {"statement": " "}),
        (ctx(evidence=(src,)), {"outcome": "maybe"}),
        (ctx(evidence=(src,)), {"outcome": "refuted", "suspected_cause": "  "}),
        (ctx(evidence=(src,)), {"context_values": {"x": object()}}),
    ]:
        with pytest.raises(WriteRejected):
            svc.record_hypothesis(c_, **{**base, **override})
    assert rows(svc, "hypothesis") == 0


def test_evidence_may_be_memory_item_or_raw_capture(svc: WriteService) -> None:
    c = case(svc)
    r = raw(svc)
    svc.record_hypothesis(
        ctx(evidence=(c, r)), case_id=c, statement="h", context_values={}, outcome="open", suspected_cause=None
    )
    assert rows(svc, "hypothesis") == 1


def test_propose_term(svc: WriteService) -> None:
    tid = svc.propose_term(ctx(), source_term="Auftrag", target_term="order", definition="d", context="shop")
    assert svc.conn.execute("select status, target_term from term where id=?", (tid,)).fetchone() == (
        "proposed",
        "order",
    )
    assert svc.conn.execute("select operation from protocol where target_id=?", (tid,)).fetchone() == ("create",)
    with pytest.raises(WriteRejected):
        svc.propose_term(ctx(), source_term=" ", target_term="x", definition="d", context="c")
    with pytest.raises(WriteRejected):
        svc.propose_term(ctx(), source_term="x", target_term="", definition="d", context="c")
    assert rows(svc, "term") == 1


def test_protocol_row_copies_context(svc: WriteService) -> None:
    src = source(svc)
    svc.record_answer(
        ctx(evidence=(src,), session_id="sess", agent_type="curator-ish", occasion="o:1", run_kind="evaluation"),
        question_id=question(svc),
        context_values={},
        content="x",
        verification="self",
        source_id=src,
    )
    assert svc.conn.execute(
        "select actor, session_id, agent_type, occasion, run_kind, at from protocol order by rowid desc limit 1"
    ).fetchone() == ("memory", "sess", "curator-ish", "o:1", "evaluation", "2026-12-22T00:00:00Z")


def test_database_constraint_violation_becomes_write_rejected(tmp_path: Path) -> None:
    conn = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    svc = WriteService(conn, clock=lambda: NOW, new_id=lambda prefix: f"{prefix}-fixed")
    svc.create_source(ctx(), kind="test", location="l", trust="high")
    with pytest.raises(WriteRejected, match="constraint"):
        svc.create_source(ctx(), kind="test", location="l", trust="high")
    assert rows(svc, "source") == 1
    assert rows(svc, "protocol") == 1
    conn.close()


def test_rejected_write_leaves_no_open_transaction(svc: WriteService) -> None:
    with pytest.raises(WriteRejected):
        svc.create_source(ctx(), kind="test", location="l", trust="bogus")
    assert not svc.conn.in_transaction
