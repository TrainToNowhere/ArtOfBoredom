import sqlite3
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from silly_questions.daemon.client import DaemonError, DaemonUnavailable
from silly_questions.store.db import open_store

from gambler.memory import (
    EMBED_BATCH,
    LessonUnreadable,
    available,
    embed_in,
    reported_in,
    standing_in,
    strict,
    unmarked_cases,
)
from tests.conftest import T0
from tests.helpers import forecast

PROTOCOL = (
    "insert into protocol(id, at, actor, session_id, operation, target_id, occasion, justification, run_kind) "
    "values (?1, 't', 'memory', ?3, 'create', ?2, 'case:' || ?2, 'x', 'real')"
)


class FakeDaemon:
    def __init__(self, answer: Any) -> None:
        self.answer = answer

    def call(self, op: str, args: Mapping[str, Any]) -> Any:
        assert (op, args) in [("health", {}), ("get", {"id": "lesson_a"})]
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_only_checked_situations_count_as_reported() -> None:
    cases = [
        {"began_at": "2027-01-01T00:00:00.000Z", "verification": "logic"},
        {"began_at": "2027-01-02T00:00:00.000Z", "verification": "self"},
    ]
    assert reported_in(FakeDaemon({"status": "active", "evidence_cases": cases}))("lesson_a") == {T0}


def test_texts_are_embedded_in_small_batches() -> None:
    class Model:
        def __init__(self) -> None:
            self.sizes: list[int] = []

        def call(self, op: str, args: Mapping[str, Any]) -> Any:
            assert op == "embed"
            self.sizes.append(len(args["texts"]))
            return {"model": "m", "vectors": [[1.0] for _ in args["texts"]]}

    model = Model()
    assert embed_in(model)(["x"] * (EMBED_BATCH + 1)) == ("m", [[1.0]] * (EMBED_BATCH + 1))
    assert embed_in(model)([]) == ("m", [])
    assert model.sizes == [EMBED_BATCH, 1, 0]


def test_a_memory_without_the_operation_counts_as_silent() -> None:
    class Old:
        def call(self, op: str, args: Mapping[str, Any]) -> Any:
            raise DaemonError("invalid", "unknown op")

    with pytest.raises(DaemonUnavailable, match="unknown op"):
        embed_in(Old())(["x"])


def test_an_unknown_lesson_is_not_an_empty_one() -> None:
    assert reported_in(FakeDaemon(DaemonError("invalid", "unknown id")))("lesson_a") is None


def test_a_replaced_lesson_takes_no_evidence() -> None:
    assert reported_in(FakeDaemon({"status": "invalidated", "evidence_cases": []}))("lesson_a") is None


def test_a_missing_daemon_does_not_make_a_lesson_unknown() -> None:
    for question in (reported_in, standing_in):
        with pytest.raises(DaemonUnavailable):
            question(FakeDaemon(DaemonUnavailable("x")))("lesson_a")


def test_a_lesson_that_cannot_be_read_waits_without_holding_up_the_others() -> None:
    broken = FakeDaemon(DaemonError("internal", "OperationalError"))
    assert reported_in(broken)("lesson_a") is None  # its evidence is passed over in this run
    with pytest.raises(LessonUnreadable):
        standing_in(broken)("lesson_a")


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"status": "active", "standing": "confirmed"}, "confirmed"),
        ({"status": "invalidated", "standing": "confirmed"}, None),  # replaced by another version
        ({"status": "active", "kind": "answer"}, None),
        (DaemonError("invalid", "unknown id"), None),
    ],
)
def test_the_standing_is_that_of_the_memory(answer: Any, expected: str | None) -> None:
    assert standing_in(FakeDaemon(answer))("lesson_a") == expected


@pytest.mark.parametrize(
    ("cases", "came_true", "rate", "expected"),
    [(20, 18, 0.5, "confirmed"), (19, 19, 0.5, "open"), (20, 18, 0.7, "open"), (0, 0, 0.5, "open")],
)
def test_a_rule_must_also_beat_the_base_rates_of_the_days_of_its_tests(
    book: sqlite3.Connection, cases: int, came_true: int, rate: float, expected: str
) -> None:
    for i in range(cases):
        forecast_id = forecast(book, T0 + timedelta(days=i), base_rate=rate + (i % 2 - 0.5) / 10)
        book.execute("insert into settlement values (?, 1, 'x', '1', ?)", (forecast_id, i < came_true))
        book.execute("insert into evidence(forecast_id, lesson_id) values (?, 'lesson_a')", (forecast_id,))
    assert strict(book, lambda _: "confirmed")("lesson_a") == expected
    book.execute("insert into pattern values ('pat_1', 1, '{}', 20, 0.6, 0.5, 1, 'x')")
    book.execute("insert into watch values ('pat_1', 'exp_1', 'lesson_a', 'x', null)")
    assert strict(book, lambda _: "confirmed")("lesson_a") == "open"  # the agent made these tests, not the script
    assert strict(book, lambda _: "refuted")("lesson_a") == "refuted"
    assert strict(book, lambda _: None)("lesson_a") is None


@pytest.mark.parametrize(
    ("answer", "expected"),
    [({"status": "ok"}, True), (DaemonUnavailable("x"), False), (DaemonError("internal", "x"), False)],
)
def test_availability(answer: Any, expected: bool) -> None:
    assert available(FakeDaemon(answer)) is expected


def test_cases_without_the_mark_are_found(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    assert unmarked_cases(path, ["s1"]) == []
    conn = open_store(path, tmp_path / "quarantine.db", vector_dim=4)
    conn.execute("insert into task_family(id, created_at) values ('f', 't')")
    conn.execute("insert into category values ('cat', 'Gambler', 't')")
    for case, session in (("marked", "s1"), ("unmarked", "s2"), ("foreign", "s3")):
        conn.execute("insert into memory_item(id, kind, created_at) values (?, 'case', 't')", (case,))
        conn.execute(
            "insert into task_case(id, task, language, success_criterion, criterion_set_at, verifiability, outcome, "
            "verification, family_id, run_kind, recorded_at) "
            "values (?, 'x', 'en', 'x', 't', 'human', 'open', 'none', 'f', 'real', 't')",
            (case,),
        )
        conn.execute(PROTOCOL, (f"p_{case}", case, session))
    conn.execute("insert into item_category(item_id, category_id) values ('marked', 'cat')")
    conn.close()
    assert unmarked_cases(path, ["s1", "s2"]) == ["unmarked"]
